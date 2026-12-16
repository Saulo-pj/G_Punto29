# Despliegue en Railway

## Requisitos
- Conectar el repositorio a Railway.
- Crear un servicio de PostgreSQL en Railway.
- Definir las variables de entorno.

## Variables de entorno
- `SECRET_KEY`: clave larga y privada.
- `DATABASE_URL`: la entrega Railway Postgres. En producción, el proceso falla al iniciar si falta o apunta a SQLite, para evitar guardar datos en el filesystem efímero.
- `FLASK_DEBUG=0` en produccion.
- `PORT`: Railway la asigna automáticamente; el `Procfile` enlaza Gunicorn a `0.0.0.0:$PORT`.
- `GOOGLE_DRIVE_FOLDER_ID`: solo el ID de la carpeta de Drive, sin URL.
- Para un Drive personal, configurar estas tres variables secretas de OAuth:
  - `GOOGLE_DRIVE_OAUTH_CLIENT_ID`
  - `GOOGLE_DRIVE_OAUTH_CLIENT_SECRET`
  - `GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN`
- Para reautorizar el Drive personal desde la aplicación, configurar también
  `GOOGLE_DRIVE_OAUTH_REDIRECT_URI` con el URI de callback de abajo y agregar ese mismo
  URI en Google Cloud Console como URI de redireccion autorizado:
  `https://web-production-92072.up.railway.app/admin/google-drive/oauth/callback`
- Para una Unidad compartida de Google Workspace, se puede usar `GOOGLE_SERVICE_ACCOUNT_JSON`
  con el JSON de la cuenta de servicio y agregar esa cuenta a la Unidad compartida.
- Si se configura alguna variable OAuth, las tres son obligatorias y OAuth tiene prioridad
  sobre `GOOGLE_SERVICE_ACCOUNT_JSON`.

## Arranque
- El proyecto usa `Procfile` con:
  - `web: gunicorn app:app`
- PostgreSQL usa `psycopg[binary]` (version 3). La app normaliza los prefijos
  `postgres://`, `postgresql://` y `postgresql+psycopg2://` a `postgresql+psycopg://`,
  conservando usuario, clave, servidor y parametros.
- `railway.json` configura `/health`: comprueba que la app y la base respondan
  antes de considerar saludable un despliegue.
- `Procfile` inicia Gunicorn con el worker threaded que usa la aplicación.
- Si aparece `ModuleNotFoundError: No module named 'psycopg'`, comprobar que
  Railway construya el ultimo commit de `main`; repetir el despliegue de una
  version anterior puede reutilizar dependencias que no incluyen ese controlador.

## Comportamiento al iniciar
- La app crea las tablas si la base esta vacia.
- La app siembra los datos esenciales iniciales cuando encuentra la base vacia.
- Si no hay sedes, crea solo `Almacen` para la configuracion inicial. Si ya hay sedes, conserva las registradas y no agrega `Sede_17` ni `Sede_20` al reiniciar o desplegar.
- Las sedes se guardan en la base indicada por `DATABASE_URL`, no en GitHub. Las sedes de ejemplo creadas por versiones anteriores se pueden eliminar desde Ajustes si no tienen datos asociados.
- El login usa sesiones persistentes por equipo.

## Archivos que no debes subir
- `.env`
- `.venv/`
- `__pycache__/`
- `cookies.txt`

## Pasos recomendados
1. Subir el proyecto a GitHub.
2. Conectar Railway al repositorio.
3. Agregar PostgreSQL.
4. Copiar `DATABASE_URL` a las variables del servicio web.
5. Definir `SECRET_KEY`.
6. Desplegar.

## Archivos e imágenes
- La integración de Drive usa cargas reanudables; los archivos no se hacen públicos y se sirven mediante rutas autenticadas de la aplicación.
- Para un Drive personal, crear credenciales OAuth para una aplicación web en Google Cloud,
  habilitar Google Drive API y autorizar la cuenta propietaria de la carpeta con el alcance
  `https://www.googleapis.com/auth/drive`. El URI de redireccion de OAuth Playground,
  si se usa para obtener el refresh token, es `https://developers.google.com/oauthplayground`.
  Guardar el client ID, client secret y refresh token solo en las variables secretas de Railway.
- Un administrador general autenticado puede iniciar una autorización forzada en
  `https://web-production-92072.up.railway.app/admin/google-drive/oauth/authorize`.
  La autorización solicita acceso offline y consentimiento. El callback protegido muestra
  el refresh token una vez; cópialo directamente a `GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN` en
  Railway y vuelve a desplegar. La aplicación no lo guarda en la base de datos ni lo escribe
  en logs.
- Los refresh tokens de una aplicación OAuth externa que permanece en estado de pruebas
  pueden caducar a los 7 dias para alcances de Drive. Para uso continuo en Railway, publicar
  la aplicación y completar la verificacion de Google que corresponda.
- Para usar una cuenta de servicio, habilitar Google Drive API y dar acceso de escritura
  a esa cuenta en una Unidad compartida. Una cuenta de servicio no es la propietaria de un
  Drive personal ni tiene cuota propia para almacenar archivos allí.
- El arranque de producción falla si falta o es inválida la configuración de Drive.
- En producción, si falla la subida de un adjunto de caja, el movimiento no se confirma. En desarrollo local se mantiene el almacenamiento privado de perfil como alternativa; no usar ese fallback local en Railway.
- Antes de abrir el servicio, hacer una subida y lectura de prueba en una cuenta/carpeta de staging. Los tests locales simulan la API y no verifican las credenciales remotas de Railway.
