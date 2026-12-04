<?php
/**
 * Popolo Rewards → Mautic (club.popolopizza.com).
 *
 * Estándar de la industria (como Mailchimp/Brevo para WooCommerce): cuando un
 * pedido se hace con la casilla "Deseo unirme a Popolo Rewards" marcada —que
 * incluye aceptar ofertas—, la tienda manda el contacto a la API REST de
 * Mautic EN SEGUNDO PLANO (Action Scheduler). El pedido nunca espera ni falla
 * por Mautic; si Mautic no responde, se reintenta.
 *
 * Reglas (acordadas con la sesión Mautic, 2026-12-04):
 *  - Se busca por email; se crea o actualiza sin pisar con vacíos.
 *  - origen_alta solo al crear; rewards_fecha_alta solo si está vacía.
 *  - Queda en el segmento popolo-rewards y con el tag canal-web.
 *  - DNC de email: se quita SOLO si es manual (razón 3) Y su comentario es
 *    "Cliente de agregador…". Bajas (1), rebotes (2) y otros manuales NO.
 *  - Casilla desmarcada → no se manda nada.
 *
 * Configuración (wp_options; en las sedes, si está vacía, se usa la del
 * sitio raíz): popolo_mautic_url, popolo_mautic_user, popolo_mautic_pass,
 * popolo_mautic_segment (alias, por defecto popolo-rewards).
 */

if (!defined('ABSPATH')) {
    exit;
}

class Popolo_Mautic_Sync {

    const HOOK        = 'popolo_mautic_push_contact';
    const GROUP       = 'popolo-mautic';
    const MAX_TRIES   = 6;
    const RETRY_DELAY = [300, 900, 3600, 3 * 3600, 12 * 3600]; // segundos

    private static ?self $instance = null;

    public static function get_instance(): self {
        if (self::$instance === null) {
            self::$instance = new self();
        }
        return self::$instance;
    }

    private function __construct() {
        // Después de que capture_block_data guardó la casilla en el pedido.
        add_action('woocommerce_store_api_checkout_order_processed', [$this, 'queue_order'], 40);
        add_action(self::HOOK, [$this, 'push'], 10, 2);
    }

    /* ── Configuración ───────────────────────────────────────────────── */

    private static function opt(string $key): string {
        $v = (string) get_option($key, '');
        if ($v === '' && is_multisite() && !is_main_site()) {
            $v = (string) get_blog_option(get_main_site_id(), $key, '');
        }
        return trim($v);
    }

    private static function configured(): bool {
        return self::opt('popolo_mautic_url') !== '' && self::opt('popolo_mautic_user') !== '';
    }

    /* ── Encolar ─────────────────────────────────────────────────────── */

    public function queue_order(WC_Order $order): void {
        if ($order->get_meta('_popolo_rewards_join') !== 'yes' || !$order->get_billing_email()) {
            return;
        }
        if (!self::configured() || !function_exists('as_enqueue_async_action')) {
            $order->add_order_note('Mautic: no configurado, el contacto no se envió.');
            return;
        }
        as_enqueue_async_action(self::HOOK, [$order->get_id(), 1], self::GROUP);
    }

    /* ── Enviar (corre en segundo plano) ─────────────────────────────── */

    public function push(int $order_id, int $attempt = 1): void {
        $order = wc_get_order($order_id);
        if (!$order || $order->get_meta('_popolo_mautic_contact_id')) {
            return; // borrado o ya enviado
        }
        try {
            $contact_id = $this->upsert_contact($order);
            $order->update_meta_data('_popolo_mautic_contact_id', $contact_id);
            $order->save_meta_data();
            $order->add_order_note(sprintf('Mautic: contacto #%d suscrito (Popolo Rewards).', $contact_id));
        } catch (Throwable $e) {
            if ($attempt < self::MAX_TRIES && function_exists('as_schedule_single_action')) {
                $delay = self::RETRY_DELAY[$attempt - 1] ?? 12 * 3600;
                as_schedule_single_action(time() + $delay, self::HOOK, [$order_id, $attempt + 1], self::GROUP);
            } else {
                $order->add_order_note('Mautic: no se pudo enviar el contacto tras varios intentos: ' . $e->getMessage());
            }
            // Que Action Scheduler lo registre como fallido (visible en Herramientas → Acciones programadas)
            throw $e;
        }
    }

    private function upsert_contact(WC_Order $order): int {
        $email    = strtolower(trim($order->get_billing_email()));
        $existing = $this->find_contact($email);
        $now      = gmdate('Y-m-d H:i:s');
        $sede     = $this->sede_slug();

        $fields = array_filter([
            'firstname'             => $order->get_billing_first_name(),
            'lastname'              => $order->get_billing_last_name(),
            'email'                 => $email,
            'phone'                 => $order->get_billing_phone(),
            'distrito'              => $order->get_shipping_city() ?: $order->get_billing_city(),
            'sede'                  => $sede,
            'rewards_socio'         => 1,
            'consentimiento_fuente' => sprintf('checkout-woo v1 #%s %s', $order->get_order_number(), $sede ?: 'raiz'),
            'consentimiento_fecha'  => $now,
        ], fn($v) => $v !== '' && $v !== null);

        if (!$existing) {
            $fields['origen_alta']        = 'woocommerce';
            $fields['rewards_fecha_alta'] = gmdate('Y-m-d');
        } elseif (empty($existing['fields']['all']['rewards_fecha_alta'])) {
            $fields['rewards_fecha_alta'] = gmdate('Y-m-d');
        }
        $fields['tags']              = ['canal-web'];
        $fields['overwriteWithBlank'] = false;

        if ($existing) {
            $id = (int) $existing['id'];
            $this->request('PATCH', "contacts/{$id}/edit", $fields);
        } else {
            $res = $this->request('POST', 'contacts/new', $fields);
            $id  = (int) ($res['contact']['id'] ?? 0);
            if (!$id) {
                throw new RuntimeException('Mautic no devolvió el id del contacto');
            }
        }

        $this->lift_manual_dnc($id, $existing);
        $this->add_to_segment($id);
        return $id;
    }

    private function find_contact(string $email): ?array {
        $res = $this->request('GET', 'contacts?' . http_build_query([
            'search' => 'email:' . $email, 'limit' => 1, 'minimal' => 'false',
        ]));
        $contacts = $res['contacts'] ?? [];
        return $contacts ? (array) reset($contacts) : null;
    }

    /** Quita un DNC de email SOLO si es manual (3) y viene del sync de
     * agregadores ("Cliente de agregador…"). Bajas (1), rebotes (2) y otros
     * DNC manuales (p. ej. alguien pidió la baja por teléfono) se respetan. */
    private function lift_manual_dnc(int $id, ?array $existing): void {
        if (!$existing) {
            return;
        }
        $full = $this->request('GET', "contacts/{$id}");
        foreach ((array) ($full['contact']['doNotContact'] ?? []) as $dnc) {
            if (($dnc['channel'] ?? '') === 'email' && (int) ($dnc['reason'] ?? 0) === 3
                && stripos((string) ($dnc['comments'] ?? ''), 'agregador') !== false) {
                $this->request('POST', "contacts/{$id}/dnc/email/remove");
                return;
            }
        }
    }

    private function add_to_segment(int $id): void {
        static $segment_id = null;
        if ($segment_id === null) {
            $alias = self::opt('popolo_mautic_segment') ?: 'popolo-rewards';
            $res   = $this->request('GET', 'segments?' . http_build_query(['search' => $alias, 'limit' => 50]));
            foreach ((array) ($res['lists'] ?? []) as $seg) {
                if (($seg['alias'] ?? '') === $alias) {
                    $segment_id = (int) $seg['id'];
                    break;
                }
            }
            $segment_id = $segment_id ?: 0;
        }
        if ($segment_id) {
            $this->request('POST', "segments/{$segment_id}/contact/{$id}/add");
        }
    }

    private function sede_slug(): string {
        if (!is_multisite() || is_main_site()) {
            return '';
        }
        $host = wp_parse_url(home_url(), PHP_URL_HOST) ?: '';
        $slug = sanitize_key(explode('.', $host)[0] ?? '');
        // Mautic rechaza TODO el contacto si la sede no está en su lista.
        return in_array($slug, ['miraflores', 'sanisidro', 'chacarilla'], true) ? $slug : '';
    }

    /* ── HTTP ────────────────────────────────────────────────────────── */

    private function request(string $method, string $path, array $body = []): array {
        $url  = rtrim(self::opt('popolo_mautic_url'), '/') . '/api/' . $path;
        $args = [
            'method'  => $method,
            'timeout' => 15,
            'headers' => [
                'Authorization' => 'Basic ' . base64_encode(self::opt('popolo_mautic_user') . ':' . self::opt('popolo_mautic_pass')),
                'Content-Type'  => 'application/json',
                'Accept'        => 'application/json',
            ],
        ];
        if ($body) {
            $args['body'] = wp_json_encode($body);
        }
        $res = wp_remote_request($url, $args);
        if (is_wp_error($res)) {
            throw new RuntimeException('Mautic: ' . $res->get_error_message());
        }
        $code = (int) wp_remote_retrieve_response_code($res);
        $data = json_decode(wp_remote_retrieve_body($res), true);
        if ($code >= 400) {
            $msg = $data['errors'][0]['message'] ?? wp_remote_retrieve_response_message($res);
            throw new RuntimeException("Mautic {$method} {$path}: HTTP {$code} {$msg}");
        }
        return is_array($data) ? $data : [];
    }
}
