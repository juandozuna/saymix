# Saymix @VERSION@: guía de instalación

Saymix permite que un asistente de IA (Claude, Codex, Cursor, Gemini CLI) mire y controle una Behringer X32 por la red:
leer nombres y niveles de canales, mover canales, cambiar envíos, guardar escenas.

**Los cambios llegan al PA al instante y no se confirman.** Pruébalo primero con el sistema apagado o las salidas
principales silenciadas. Los cambios quedan registrados y casi todos se pueden deshacer ("deshaz eso").

## Antes de empezar

- Una computadora en la **misma red** que la consola (cable o Wi-Fi del mismo router).
- Una aplicación de IA ya instalada: Claude Desktop, Claude Code, Codex, Cursor o Gemini CLI.
- Internet, una vez: el instalador descarga Python y algunas bibliotecas.
- La dirección IP de la consola si la sabes (en la X32: Setup > Network). El instalador también puede buscarla.

## Instalar en Mac

1. Cierra las aplicaciones de IA que quieras conectar, para que no sobrescriban los ajustes nuevos. Descomprime la descarga (doble clic en `saymix.zip`). Mantén junta la carpeta `saymix`.
2. Abre **Terminal** (Cmd+Espacio, escribe "Terminal").
3. Escribe `bash ` (con un espacio detrás), **arrastra el archivo `install-mac.sh` de la carpeta a la ventana de Terminal** y pulsa **Enter**.
   (Así macOS no bloquea un script descargado.)
4. Si dice que necesita `uv` (una herramienta pequeña y gratuita que instala programas de Python), escribe `s` y Enter.
5. Elige tu consola de la lista (o escribe su IP) y elige las aplicaciones de IA que conectar (Enter = todas las encontradas).
6. Abre de nuevo la aplicación de IA.

## Instalar en Windows

1. Cierra las aplicaciones de IA que quieras conectar. Descomprime la descarga (clic derecho en `saymix.zip` > Extraer todo).
2. Clic derecho en `install-windows.ps1` > **Ejecutar con PowerShell**.
3. Si Windows lo bloquea, abre PowerShell en esa carpeta y ejecuta:
   `powershell -ExecutionPolicy Bypass -File install-windows.ps1`
4. Responde las mismas preguntas que en Mac y reinicia la aplicación de IA.

## Primeras frases

Abre la aplicación de IA y di:

- "Dame un resumen de mi X32."
- "¿Qué canales están en mute?"
- "Guarda una copia de la consola antes de empezar."
- "Mueve el canal 12 a la posición 5." (Pide antes una simulación: "enséñame qué cambiaría".)
- "Arma los in-ears de Ana. Canta, en el bus 3." Después de la prueba de sonido: "Recuerda la mezcla de Ana."
- "Deshaz el último cambio."

Si un resultado menciona "problems", la consola ignoró parte de la petición. Pide al asistente que lo cuente.

## Comandos peligrosos

Reset de fábrica, formatear la tarjeta SD, borrar grabaciones y cambiar la IP de la consola están **desactivados**.
El instalador nunca los activa.

## Actualizar

Descarga el nuevo `saymix.zip`, descomprímelo y ejecuta el instalador otra vez. Se conservan tu consola y tus ajustes.

## Desinstalar

1. Ejecuta `setup --remove` para quitar la X32 de tus aplicaciones de IA (se hacen copias de seguridad):
   Mac: `~/.local/bin/saymix setup --remove` (o la ruta que mostró el instalador).
   Windows: `saymix setup --remove` en PowerShell, con la ruta completa que mostró el instalador si hace falta.
2. Después ejecuta `uv tool uninstall saymix` (si no encuentra `uv`, usa `~/.local/bin/uv` en Mac o `%USERPROFILE%\.local\bin\uv.exe` en Windows).

El registro de cambios y las instantáneas quedan en la carpeta `.x32_mcp` de tu carpeta de usuario; bórrala si no las quieres.

## Solución de problemas

- **"Ninguna consola respondió."** Comprueba que la computadora y la consola están en la misma red y que ningún cortafuegos
  bloquea la conexión. Escribe la IP a mano.
- **La aplicación de IA no muestra la X32.** Ciérrala por completo (Cmd+Q en Mac, ciérrala también en la bandeja del sistema
  en Windows) y ábrela de nuevo. Ejecuta el instalador otra vez y comprueba que tu aplicación aparece en la lista.
- **"OMITIDO ... no se puede leer".** El archivo de ajustes de esa aplicación está dañado; el instalador no lo toca.
  Arréglalo o renómbralo y ejecuta el instalador de nuevo. Las demás aplicaciones sí se configuran.
- **Aviso "... is not on your PATH".** Puedes ignorarlo; a las aplicaciones se les da la ruta completa.
- **Errores sin conexión.** Conéctate a internet y ejecuta el instalador de nuevo.
- **Copias de seguridad.** Antes de cambiar un archivo de ajustes, el instalador guarda una copia a su lado llamada `...x32-backup-<fecha>`.
- **Varias aplicaciones a la vez.** No hay problema: cada una arranca su copia y se turnan para escribir en la consola.

## Límites, con sinceridad

- Solo se ha comprobado **una X32 con firmware 4.06** en hardware real.
- La **Midas M32 no se ha probado**.
- **En Windows** el instalador y las pruebas pasan automáticamente, pero nadie lo ha usado todavía con una consola real.
- En la X32 real solo se ejecutó: lectura, cambios sueltos, deshacer, guardar escenas, renombrar, envíos a bus y reordenar.
  Todo lo demás solo se ha ejecutado contra un simulador.
- No puede actualizar el firmware de la consola ni leer una escena guardada sin cargarla.
- Sin relación con Behringer, Midas ni ninguna empresa de IA. Licencia MIT, sin garantía.
