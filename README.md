# Monitor de CDJ-3000 usados en Guitar Center

Este repositorio revisa solo, cada 20 minutos, los Pioneer y AlphaTheta **CDJ-3000** y **CDJ-3000X usados** publicados en Guitar Center. Cuando aparece un listado que todavía no se había visto, manda el mismo aviso por [ntfy](https://ntfy.sh) y por correo de Gmail.

Corre en GitHub Actions, en el runner gratuito. No hace falta un ordenador encendido, un navegador ni intervenir: cada ejecución consulta el buscador público de la tienda, compara con `seen.json` y termina.

Ignora equipos nuevos y accesorios (fundas, cables, soportes, mochilas y similares).

## Qué incluye el aviso

El aviso de un listado nuevo va en español y trae:

- título del anuncio
- precio
- condición
- tienda
- enlace al listado

En ntfy la prioridad es 5. El asunto del correo es del estilo `[CDJ-3000] 1 usado(s) nuevo(s) en Guitar Center`.

Si ntfy falla, igual se intenta el correo, y al revés. La ejecución queda en rojo solo cuando fallan los dos. Con que uno llegue, el listado se marca como visto. Los logs no escriben los secretos.

Los IDs que ya se avisaron quedan en `seen.json`. No se vuelven a enviar.

## Suscribirse en la app ntfy

1. Instala ntfy ([Android](https://play.google.com/store/apps/details?id=io.heckel.ntfy), [iOS](https://apps.apple.com/app/ntfy/id1625396347)) o abre [ntfy.sh](https://ntfy.sh) en el navegador.
2. Pulsa **+** (Subscribe / Suscribirse).
3. En el tema, escribe el valor del secreto `NTFY_TOPIC` de este repositorio.
4. Guarda. Los avisos llegan solos. No hace falta crear una cuenta.

El tema no está en el código. El workflow lo lee del secreto para no publicarlo en un repositorio público. Quien tenga el tema puede leer los avisos.

## Ejecutarlo a mano

En GitHub:

1. Abre **Actions**.
2. Elige **Monitor CDJ-3000**.
3. Pulsa **Run workflow** y confirma en `main`.

También corre en cada push a `main` (un commit que solo cambia `seen.json` o `fetch_state.json` no dispara otra ejecución).

En tu máquina:

```bash
python3 -m pip install -r requirements.txt
export NTFY_TOPIC='el-tema-de-ntfy'
export SMTP_USER='tu-cuenta@gmail.com'
export SMTP_PASS='la-contraseña-de-aplicacion'
export MAIL_TO='quien-recibe@gmail.com'
python3 monitor.py
```

Si no queda ningún canal configurado, el script termina con código distinto de cero y no envía nada.

El horario automático es `*/20 * * * *` (UTC). GitHub a veces retrasa unos minutos las ejecuciones programadas cuando hay mucha carga. Esas ejecuciones no mandan avisos de prueba.

## Aviso de prueba

Para comprobar ntfy y el correo sin esperar un listado nuevo:

- En **Run workflow**, marca **Enviar aviso de prueba (ntfy y correo)** y ejecuta.
- O haz un push a `main` cuyo mensaje de commit contenga `[test-alert]`.

El texto es `Prueba del monitor CDJ-3000 desde GitHub Actions`. El cron no lo reenvía.

## Secretos y permiso de escritura

En el repositorio: **Settings → Secrets and variables → Actions → New repository secret**.

| Nombre | Valor |
| --- | --- |
| `NTFY_TOPIC` | el tema de ntfy al que te suscribiste |
| `SMTP_USER` | la cuenta de Gmail que envía |
| `SMTP_PASS` | una contraseña de aplicación de esa cuenta, no la contraseña normal |
| `MAIL_TO` | la dirección que recibe el aviso |

El correo sale por `smtp.gmail.com` puerto 465 (SSL). En el iPhone, el aviso queda en Mail y puede mostrarse en la pantalla de bloqueo.

El workflow guarda `seen.json` y `fetch_state.json` con el `GITHUB_TOKEN` por defecto, y solo cuando cambian. En **Settings → Actions → General → Workflow permissions** tiene que estar permitido **Read and write permissions**. Si esa opción está en solo lectura, el paso que hace commit falla y un listado nuevo podría avisarse otra vez en la siguiente ejecución.

## Si Guitar Center no responde

El error queda en el log de Actions y esa ejecución termina en rojo. A la tercera vez seguida se manda un solo aviso de advertencia. No se repite hasta que una consulta vuelva a funcionar.

Si el aviso de un listado nuevo no llega ni por ntfy ni por correo, ese ID no se marca como visto: la siguiente ejecución lo reintenta. La advertencia de fallos también sale por los dos canales, una sola vez.

No borres `seen.json`. Si falta, el script se detiene y no avisa, para no tratar todo el catálogo como nuevo.

## El cron no se apaga a los 60 días

GitHub desactiva los workflows programados de un repositorio público cuando pasan 60 días sin ningún commit. Cada listado nuevo ya deja un commit. Si pasan 45 días sin cambios, el mismo workflow crea un commit vacío de keepalive para que el horario siga activo.
