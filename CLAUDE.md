# Popolo Loyalty (Popolo Rewards) — Contexto del proyecto

## Reglas de trabajo
- **NO ejecutes nada hasta que Carlos diga "plomo"** (o "aplica"/"si") — siempre mostrá los cambios propuestos primero.
- Dev primero: probar en el Lenovo, testear vos mismo, esperar confirmación, luego push a git.
- **No pushees a git hasta que Carlos lo verifique y lo autorice.** Ramas, nunca directo en main.
- Datos de prueba: limpiarlos solos al terminar.

## Las 3 piezas
| Pieza | Carpeta | Qué es |
|---|---|---|
| Addon Odoo | `odoo-addon/loyalty_rewards_api/` | API `/api/loyalty/*` (controlador `controllers/main.py`) + ajuste POS (`models/pos_order.py`: el POS no crea tarjetas solo, inscripción manual) |
| Plugin WordPress | `wordpress-plugin/` (`popolo-loyalty-sync`) | Campos de checkout, banner de puntos, registro, sync de pedidos, puente de cupones |
| Frontend | `frontend/` (Next.js 14) | rewards.popolopizza.com: login y registro con código por correo, panel de puntos |

## Dónde corre (actualizado 2026-12-02)
Todo en el EC2 de Odoo `ubuntu@35.155.38.174` (el servidor viejo de WP 54.149.27.19 está APAGADO; no usar scp manual ni la clave `popolopizza`).

| Pieza | Producción | Versión |
|---|---|---|
| Addon Odoo | checkout `/home/ubuntu/popolo-loyalty-rewards`, rama **`prod/rewards-en-produccion`** (symlink desde `/opt/odoo/custom-addons`) | detrás de `main` a propósito: "cupones por sede" (`/coupon-validate`, `/coupon-consume`) sigue SIN activar por decisión de Carlos (07-19) |
| Frontend | mismo checkout, Docker compose project `loyalty-rewards` (contenedor `loyalty-rewards-frontend-1`, 127.0.0.1:3010, nginx vhost `rewards`). `.env` con secretos (600, gitignored) | idem |
| Plugin WP | worktree `/home/ubuntu/popolo-loyalty-rewards-main` en rama **`main`**; el symlink `wp-content/plugins/popolo-loyalty-sync` apunta a su `wordpress-plugin/` y está montado `:ro` en el contenedor `wordpress-wordpress-popolo-1` | 1.9.0 |

Mientras el addon de prod no tenga los endpoints de cupones, el plugin 1.9.0 recibe 404 y el cupón simplemente no valida (inofensivo).

### Deploy
- **Plugin WP:** commit+push a `main` → `cd /home/ubuntu/popolo-loyalty-rewards-main && git pull` → purgar caché nginx (`sudo find /var/cache/nginx/wp -type f -delete`). Subir `POPOLO_LOYALTY_VERSION` para invalidar caché del navegador.
- **Addon Odoo:** pull en `/home/ubuntu/popolo-loyalty-rewards` (rama prod) → `-u loyalty_rewards_api` (ver CLAUDE.md de `/opt/odoo-dev`).
- **Frontend:** pull en el mismo checkout → `docker compose build` + `up -d` (project `loyalty-rewards`). Imagen anterior etiquetada para volver atrás (ej. `loyalty-rewards-frontend:pre-2026-12-01`).

## Dev (Lenovo)
- Este repo vive en `/opt/odoo-dev/popolo-loyalty-rewards`, montado en Odoo dev como `/mnt/loyalty-addon`.
- En Odoo dev, `loyalty_rewards_api.wc_url` y `loyalty_rewards_api.wp_webhook_url` apuntan a un receptor falso `http://127.0.0.1:18099` (antes apuntaban a PRODUCCIÓN). No devolverlos sin que Carlos lo pida.
- Correos de dev: Mailpit http://127.0.0.1:8025.

## Seguridad de la API (desde 2026-12-01)
- `/auth`, `/lookup` y `/self-register` exigen la cabecera `X-API-Key` = `loyalty_rewards_api.sync_api_key` (lo envía el servidor del frontend, nunca el navegador).
- El registro pide un código por correo (`frontend/lib/otp.server.ts`): límites por IP y por correo. Motivo: 910 cuentas falsas creadas por robots (Tor) en nov-2026.
- El plugin WP usa `/points-by-email`, `/sync-order`, `/wc-register` (+ cupones en 1.9.0), siempre con la llave.

## Campos adicionales de checkout (WC Blocks)
Registrados en `class-checkout.php::register_block_fields()` en la ubicación `contact`:

| ID | Tipo | Label |
|---|---|---|
| `popolo-loyalty/doc-type` | select | Tipo de documento (DNI / C.E. / Pasaporte) |
| `popolo-loyalty/doc-number` | text | Número de documento |
| `popolo-loyalty/birth-date` | text | Fecha de nacimiento |

`birth-date` tiene `attributes => ['autocomplete' => 'bday', 'data-popolo-birth' => '1']` (los `data-*` pasan el filtro de WC Blocks y llegan al DOM).
También hay checkbox "Deseo factura" con RUC/Razón Social.

## Máscara de fecha (`birthday-picker.js`)
- Selectores: `[data-popolo-birth]` (checkout de bloques) y `#reg_birth_date` (My Account)
- `nativeSetter + dispatchEvent('input')` para inputs controlados por React; flag `busy` evita bucles
- `MutationObserver` + `setInterval` (500 ms, 30 ticks) para esperar a React
- **No poner `placeholder` en el campo del checkout** — se superpone con la etiqueta flotante de WC Blocks
- Formato: el usuario escribe `DD/MM/AAAA`; meta del pedido `YYYY-MM-DD` (`normalize_date()`); Odoo `res.partner.x_birth_date`

## Pendiente de julio (verificar si sigue vigente)
- Mensaje en el carrito: "Con esta compra acumularías XX puntos ¡más bonos de bienvenida!…" (el banner de puntos ya existe en el checkout; el del carrito no está confirmado).
