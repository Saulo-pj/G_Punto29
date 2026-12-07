import json
import os
import re
from urllib.parse import urlparse

import google.auth.exceptions
import requests
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials
from werkzeug.utils import secure_filename


_DRIVE_SCOPE = 'https://www.googleapis.com/auth/drive'
_DRIVE_API = 'https://www.googleapis.com/drive/v3/files'
_DRIVE_UPLOAD_API = 'https://www.googleapis.com/upload/drive/v3/files'
_ALLOWED_MIME_TYPES = {'image/jpeg', 'image/png', 'image/webp', 'application/pdf'}
_MAX_FILE_SIZE = 8 * 1024 * 1024


class DriveConfigurationError(RuntimeError):
	pass


class DriveStorageError(RuntimeError):
	pass


def _configuration():
	credentials_json = os.environ.get('GOOGLE_SERVICE_ACCOUNT_JSON', '').strip()
	folder_id = os.environ.get('GOOGLE_DRIVE_FOLDER_ID', '').strip()
	if not credentials_json:
		raise DriveConfigurationError('GOOGLE_SERVICE_ACCOUNT_JSON is required.')
	if not folder_id:
		raise DriveConfigurationError('GOOGLE_DRIVE_FOLDER_ID is required.')

	try:
		info = json.loads(credentials_json)
	except json.JSONDecodeError as exc:
		raise DriveConfigurationError('GOOGLE_SERVICE_ACCOUNT_JSON must contain valid JSON.') from exc

	if not isinstance(info, dict) or info.get('type') != 'service_account':
		raise DriveConfigurationError('Google Drive credentials must be a service account JSON object.')
	if not info.get('client_email') or not info.get('private_key'):
		raise DriveConfigurationError('The service account JSON is missing its email or private key.')
	if not re.fullmatch(r'[A-Za-z0-9_-]+', folder_id):
		raise DriveConfigurationError('GOOGLE_DRIVE_FOLDER_ID has an invalid format.')
	return info, folder_id


def _credentials():
	info, _ = _configuration()
	try:
		return Credentials.from_service_account_info(info, scopes=[_DRIVE_SCOPE])
	except (KeyError, TypeError, ValueError, google.auth.exceptions.GoogleAuthError) as exc:
		raise DriveConfigurationError('The Google service account credentials are invalid.') from exc


def _authorized_session():
	return AuthorizedSession(_credentials())


def validate_configuration():
	"""Fail fast at startup without making a network request or logging credentials."""
	_credentials()


def _check_response(response, operation):
	if not 200 <= response.status_code < 300:
		raise DriveStorageError(f'Google Drive {operation} failed with HTTP {response.status_code}.')


def _check_upload_location(location):
	parsed = urlparse(location or '')
	if parsed.scheme != 'https' or not parsed.hostname or not (
		parsed.hostname == 'googleapis.com' or parsed.hostname.endswith('.googleapis.com')
	):
		raise DriveStorageError('Google Drive returned an invalid upload URL.')
	return location


def upload_private_file(content, filename, mime_type):
	if not isinstance(content, bytes) or not content:
		raise ValueError('The file content must be non-empty bytes.')
	if len(content) > _MAX_FILE_SIZE:
		raise ValueError('The file exceeds the 8 MB storage limit.')
	if mime_type not in _ALLOWED_MIME_TYPES:
		raise ValueError('The file type is not supported for Drive storage.')

	_, folder_id = _configuration()
	session = _authorized_session()
	safe_name = secure_filename(filename) or 'punto29-upload'
	metadata = {'name': safe_name, 'mimeType': mime_type, 'parents': [folder_id]}
	init_response = None
	upload_response = None
	file_id = None

	try:
		init_response = session.post(
			_DRIVE_UPLOAD_API,
			params={'uploadType': 'resumable', 'supportsAllDrives': 'true', 'fields': 'id'},
			json=metadata,
			headers={
				'Content-Type': 'application/json; charset=UTF-8',
				'X-Upload-Content-Type': mime_type,
				'X-Upload-Content-Length': str(len(content)),
			},
			timeout=(10, 30),
		)
		_check_response(init_response, 'upload initialization')
		upload_url = _check_upload_location(init_response.headers.get('Location'))
		upload_response = session.put(
			upload_url,
			data=content,
			headers={'Content-Type': mime_type},
			timeout=(10, 60),
		)
		_check_response(upload_response, 'file upload')
		try:
			file_id = upload_response.json().get('id')
		except (AttributeError, ValueError) as exc:
			raise DriveStorageError('Google Drive returned invalid upload metadata.') from exc
	except (requests.RequestException, google.auth.exceptions.GoogleAuthError) as exc:
		raise DriveStorageError('Google Drive could not complete the upload request.') from exc
	finally:
		if init_response is not None:
			init_response.close()
		if upload_response is not None:
			upload_response.close()

	if not isinstance(file_id, str) or not file_id:
		raise DriveStorageError('Google Drive did not return a file ID.')
	return file_id


def download_private_file(file_id):
	if not isinstance(file_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', file_id):
		raise DriveStorageError('The Google Drive file ID is invalid.')

	session = _authorized_session()
	file_url = f'{_DRIVE_API}/{file_id}'
	try:
		metadata_response = session.get(
			file_url,
			params={'fields': 'name,mimeType', 'supportsAllDrives': 'true'},
			timeout=(10, 30),
		)
		_check_response(metadata_response, 'metadata lookup')
		try:
			metadata = metadata_response.json()
		except (AttributeError, ValueError) as exc:
			raise DriveStorageError('Google Drive returned invalid file metadata.') from exc

		mime_type = metadata.get('mimeType')
		if mime_type not in _ALLOWED_MIME_TYPES:
			raise DriveStorageError('The stored file type is not supported.')

		media_response = session.get(
			file_url,
			params={'alt': 'media', 'supportsAllDrives': 'true'},
			stream=True,
			timeout=(10, 60),
		)
		_check_response(media_response, 'file download')
		content = bytearray()
		for chunk in media_response.iter_content(chunk_size=64 * 1024):
			if not chunk:
				continue
			content.extend(chunk)
			if len(content) > _MAX_FILE_SIZE:
				raise DriveStorageError('The stored file exceeds the 8 MB limit.')
		if not content:
			raise DriveStorageError('Google Drive returned an empty file.')
		filename = secure_filename(metadata.get('name') or '') or 'punto29-file'
		return bytes(content), mime_type, filename
	except (requests.RequestException, google.auth.exceptions.GoogleAuthError) as exc:
		raise DriveStorageError('Google Drive could not complete the download request.') from exc
	finally:
		if 'metadata_response' in locals():
			metadata_response.close()
		if 'media_response' in locals():
			media_response.close()
