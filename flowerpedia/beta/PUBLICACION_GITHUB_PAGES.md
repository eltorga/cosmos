# Flowerpedia v0.3.9 - instalacion y publicacion

## Instalacion local

1. Haz una copia de seguridad de `private/data/` antes de actualizar.
2. Extrae este ZIP dentro de tu carpeta actual `flowerpedia/beta` y acepta combinar/reemplazar los archivos del programa.
3. **No elimines ni reemplaces `private/data/`**. Esta carpeta contiene tu base SQLite, el Excel activo, las fotografias privadas y la clave local. Este paquete no la incluye precisamente para proteger tus datos locales.
4. Ejecuta el `start.bat` de la raiz de `beta` (no el que esta dentro de `private`).
5. La ventana negra debe permanecer abierta. Abre `http://127.0.0.1:5000/admin`.

El paquete incluye `private/static/admin.css` y `private/static/admin.js`. El panel carga esos archivos mediante `/admin-static/`. Si falta alguno, el launcher ahora muestra un error claro en lugar de abrir el panel sin diseno.

Si `private/data/current_week.xlsx` no existe, la aplicacion usa `private/data_template/current_week.xlsx`. Si ya existe SQLite con productos, reconstruye el Excel desde la base de datos para no reemplazar los cambios guardados.

## Como se actualiza la web publica

`index.html` es la interfaz y no necesita reescribirse cada vez que editas un producto. La pagina lee los datos desde `catalog-public.json` (y el archivo comercial segun el rol). Al guardar cambios en el panel, Flowerpedia regenera los JSON y copia las imagenes a `assets/uploads/`; tambien sincroniza los archivos equivalentes en `docs/`.

Para publicar los cambios en Internet:

1. Guarda el producto en el panel.
2. Espera a que el guardado termine.
3. En GitHub Desktop revisa los cambios en `catalog-public.json`, `catalog-commercial.json` si lo usas, `assets/uploads/` y las copias de `docs/`.
4. Haz Commit y Push.
5. Espera a que GitHub Pages termine el despliegue y recarga con `Ctrl + F5`.

El panel no hace Push automaticamente: GitHub necesita tu Commit + Push.

## Privacidad

No publiques `private/data/`, `private/.venv/`, `private/data_template/` ni los archivos BAT. El `.gitignore` incluido los excluye.

**Aviso:** `catalog-commercial.json` contiene datos comerciales. GitHub Pages sirve los JSON como archivos publicos; un inicio de sesion hecho solo en el navegador no protege esos datos. Si no quieres que se puedan descargar los precios, hay que migrar esa parte a un backend con autenticacion real antes de publicarla.
