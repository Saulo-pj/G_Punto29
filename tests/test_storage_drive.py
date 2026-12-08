import json
import os
import unittest
from unittest.mock import Mock, patch

from storage_drive import (
    DriveConfigurationError,
    DriveStorageError,
    _authorized_session,
    _check_response,
    download_private_file,
    upload_private_file,
)


_SERVICE_ACCOUNT = {
    'type': 'service_account',
    'client_email': 'drive-test@example.test',
    'private_key': 'test-only-private-key',
}


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, headers=None, chunks=()):
        self.status_code = status_code
        self._json_data = json_data or {}
        self.headers = headers or {}
        self._chunks = chunks
        self.closed = False

    def json(self):
        return self._json_data

    def iter_content(self, chunk_size):
        return iter(self._chunks)

    def close(self):
        self.closed = True


class TestDriveStorage(unittest.TestCase):
    def setUp(self):
        self.environment = {
            'GOOGLE_SERVICE_ACCOUNT_JSON': json.dumps(_SERVICE_ACCOUNT),
            'GOOGLE_DRIVE_FOLDER_ID': 'folder_test_29',
        }

    def test_upload_creates_private_file_in_configured_folder(self):
        init_response = FakeResponse(headers={
            'Location': 'https://www.googleapis.com/upload/drive/v3/files?upload_id=test',
        })
        upload_response = FakeResponse(json_data={'id': 'file_123'})
        session = Mock()
        session.post.return_value = init_response
        session.put.return_value = upload_response

        with patch.dict(os.environ, self.environment, clear=True):
            with patch('storage_drive.Credentials.from_service_account_info', return_value=object()):
                with patch('storage_drive.AuthorizedSession', return_value=session):
                    file_id = upload_private_file(b'image-bytes', 'receipt 1.png', 'image/png')

        self.assertEqual(file_id, 'file_123')
        metadata = session.post.call_args.kwargs['json']
        self.assertEqual(metadata['parents'], ['folder_test_29'])
        self.assertEqual(metadata['name'], 'receipt_1.png')
        self.assertEqual(session.put.call_args.kwargs['data'], b'image-bytes')
        self.assertTrue(init_response.closed)
        self.assertTrue(upload_response.closed)

    def test_upload_rejects_non_google_resumable_url(self):
        session = Mock()
        session.post.return_value = FakeResponse(headers={'Location': 'https://example.test/upload'})
        with patch.dict(os.environ, self.environment, clear=True):
            with patch('storage_drive.Credentials.from_service_account_info', return_value=object()):
                with patch('storage_drive.AuthorizedSession', return_value=session):
                    with self.assertRaisesRegex(DriveStorageError, 'invalid upload URL'):
                        upload_private_file(b'image-bytes', 'receipt.png', 'image/png')
        session.put.assert_not_called()

    def test_download_returns_private_media_with_drive_metadata(self):
        metadata_response = FakeResponse(json_data={'name': 'receipt 1.png', 'mimeType': 'image/png'})
        media_response = FakeResponse(chunks=[b'image-', b'bytes'])
        session = Mock()
        session.get.side_effect = [metadata_response, media_response]
        with patch.dict(os.environ, self.environment, clear=True):
            with patch('storage_drive.Credentials.from_service_account_info', return_value=object()):
                with patch('storage_drive.AuthorizedSession', return_value=session):
                    result = download_private_file('file_123')

        self.assertEqual(result, (b'image-bytes', 'image/png', 'receipt_1.png'))
        self.assertEqual(session.get.call_count, 2)
        self.assertTrue(metadata_response.closed)
        self.assertTrue(media_response.closed)

    def test_oauth_credentials_authorize_drive_session(self):
        oauth_environment = {
            'GOOGLE_DRIVE_FOLDER_ID': 'folder_test_29',
            'GOOGLE_DRIVE_OAUTH_CLIENT_ID': 'client-id',
            'GOOGLE_DRIVE_OAUTH_CLIENT_SECRET': 'client-secret',
            'GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN': 'refresh-token',
        }
        session = Mock()
        with patch.dict(os.environ, oauth_environment, clear=True):
            with patch('storage_drive.OAuthCredentials', return_value=object()) as credentials:
                with patch('storage_drive.AuthorizedSession', return_value=session) as authorized:
                    self.assertIs(_authorized_session(), session)

        credentials.assert_called_once_with(
            token=None,
            refresh_token='refresh-token',
            token_uri='https://oauth2.googleapis.com/token',
            client_id='client-id',
            client_secret='client-secret',
            scopes=['https://www.googleapis.com/auth/drive'],
        )
        authorized.assert_called_once_with(credentials.return_value)

    def test_partial_oauth_configuration_is_rejected(self):
        with patch.dict(os.environ, {
            'GOOGLE_DRIVE_FOLDER_ID': 'folder_test_29',
            'GOOGLE_DRIVE_OAUTH_CLIENT_ID': 'client-id',
        }, clear=True):
            with self.assertRaisesRegex(
                DriveConfigurationError,
                'GOOGLE_DRIVE_OAUTH_CLIENT_ID.*GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN',
            ):
                _authorized_session()

    def test_drive_http_errors_include_safe_google_reason(self):
        response = FakeResponse(status_code=403, json_data={
            'error': {
                'status': 'PERMISSION_DENIED',
                'errors': [{'reason': 'storageQuotaExceeded'}],
            },
        })

        with self.assertRaisesRegex(
            DriveStorageError,
            'HTTP 403 \\(PERMISSION_DENIED, storageQuotaExceeded\\)',
        ):
            _check_response(response, 'file upload')

    def test_drive_configuration_requires_json_and_folder_id(self):
        with patch.dict(os.environ, {'GOOGLE_DRIVE_FOLDER_ID': 'folder_test_29'}, clear=True):
            with self.assertRaisesRegex(
                DriveConfigurationError,
                'GOOGLE_SERVICE_ACCOUNT_JSON',
            ):
                upload_private_file(b'image-bytes', 'receipt.png', 'image/png')

        with patch.dict(os.environ, {
            'GOOGLE_SERVICE_ACCOUNT_JSON': json.dumps(_SERVICE_ACCOUNT),
        }, clear=True):
            with self.assertRaisesRegex(DriveConfigurationError, 'GOOGLE_DRIVE_FOLDER_ID'):
                upload_private_file(b'image-bytes', 'receipt.png', 'image/png')


if __name__ == '__main__':
    unittest.main()
