<?php
defined('ABSPATH') || exit;

/**
 * Premio web de Popolo Rewards (decisión de Carlos 2026-12-02).
 *
 * El premio de 30 puntos (pizza familiar clásica) se canjea SOLO por la web:
 * en caja nadie puede usar puntos ajenos. El cliente elige pizza y sede en
 * rewards.popolopizza.com; Odoo le descuenta los puntos y le da un enlace
 *     https://<sede>/?popolo_premio=PREMIO-XXXXXXXXXX
 * que esta clase atiende:
 *   1. valida el código en Odoo (/premio-validate),
 *   2. mete al carrito el producto de premio (SKU PREMIO-…, oculto del
 *      catálogo) y aplica el cupón — el cliente no copia ni pega nada,
 *   3. lo deja en el carrito con un aviso de qué es su premio.
 *
 * El cupón es VIRTUAL (no existe como post en WC): 100 % de descuento, solo
 * sobre ese producto, una unidad, una sola vez y solo con el correo del
 * titular. Al procesarse el pedido se consume en Odoo (/premio-consume,
 * atómico). Si vence sin usarse, Odoo devuelve los puntos.
 */
class Popolo_Premio {

    private static ?self $instance = null;

    /** Validaciones OK de este request (code => info) */
    private array $validated = [];

    public static function get_instance(): self {
        if (null === self::$instance) {
            self::$instance = new self();
        }
        return self::$instance;
    }

    private function __construct() {
        add_action('template_redirect', [$this, 'landing'], 5);
        // Antes que el puente de cupones (prioridad 10), que no conoce PREMIO-
        add_filter('woocommerce_get_shop_coupon_data', [$this, 'virtual_coupon'], 5, 2);
        add_action('woocommerce_store_api_checkout_order_processed', [$this, 'consume'], 20);
        add_action('woocommerce_checkout_order_processed', [$this, 'consume_classic'], 20, 3);
        // El tema (popolo-app-theme) no imprime los avisos de WooCommerce:
        // el aviso del premio lo pinta esta clase en carrito y checkout.
        add_action('wp_footer', [$this, 'banner']);
    }

    public static function is_premio_code(string $code): bool {
        return stripos($code, 'premio-') === 0;
    }

    /* ── Enlace desde Rewards ─────────────────────────────────────────── */

    public function landing(): void {
        if (empty($_GET['popolo_premio']) || !function_exists('WC') || !WC()->cart) {
            return;
        }
        nocache_headers();
        $code = strtoupper(sanitize_text_field(wp_unslash($_GET['popolo_premio'])));
        $cart_url = wc_get_cart_url();

        $info = self::is_premio_code($code) ? $this->validate($code) : ['valid' => false];
        if (empty($info['valid'])) {
            $msg = ($info['reason'] ?? '') === 'used'
                ? 'Este premio ya fue usado.'
                : (($info['reason'] ?? '') === 'expired'
                    ? 'Este premio venció. Tus puntos vuelven a tu cuenta de Popolo Rewards.'
                    : 'No pudimos encontrar tu premio. Vuelve a abrirlo desde Popolo Rewards.');
            $this->flash('error', $msg);
            wp_safe_redirect($cart_url);
            exit;
        }

        $product_id = $this->product_id($info);
        if (!$product_id) {
            $this->flash('error', 'Tu premio no está disponible en esta sede. Escríbenos por WhatsApp y lo resolvemos.');
            wp_safe_redirect($cart_url);
            exit;
        }

        if (WC()->session && !WC()->session->has_session()) {
            WC()->session->set_customer_session_cookie(true);
        }

        $cart = WC()->cart;
        $in_cart = false;
        foreach ($cart->get_cart() as $item) {
            if ((int) $item['product_id'] === $product_id) {
                $in_cart = true;
                break;
            }
        }
        if (!$in_cart) {
            $cart->add_to_cart($product_id, 1);
        }

        // El cupón solo vale con el correo del titular: se lo dejamos puesto
        if (!empty($info['partner_email']) && WC()->customer && !WC()->customer->get_billing_email()) {
            WC()->customer->set_billing_email($info['partner_email']);
            WC()->customer->save();
        }

        $code_lc = wc_format_coupon_code($code);
        if (!$cart->has_discount($code_lc)) {
            wc_clear_notices();
            $cart->apply_coupon($code_lc);
            wc_clear_notices(); // el "cupón aplicado" genérico no aporta
        }

        if (WC()->session && !empty($info['partner_email'])) {
            WC()->session->set('popolo_premio_email', $info['partner_email']);
        }
        wp_safe_redirect($cart_url);
        exit;
    }

    /* ── Cupón virtual ────────────────────────────────────────────────── */

    public function virtual_coupon($data, $code) {
        if ($data !== false || !$code || !self::is_premio_code((string) $code)) {
            return $data;
        }
        $info = $this->validate(strtoupper((string) $code));
        if (empty($info['valid'])) {
            return $data;
        }
        $product_id = $this->product_id($info);
        if (!$product_id) {
            return $data;
        }
        return [
            'discount_type'          => 'percent',
            'amount'                 => 100,
            'individual_use'         => false,
            'product_ids'            => [$product_id],
            'limit_usage_to_x_items' => 1,
            // Sin usage_limit/usage_limit_per_user: en un cupón virtual (sin
            // post) WooCommerce revienta al contarlos (data store nulo en el
            // checkout de la Store API). El "un solo uso" lo garantiza Odoo
            // al consumir el código de forma atómica.
            'email_restrictions'     => !empty($info['partner_email']) ? [$info['partner_email']] : [],
            'description'            => 'Popolo Rewards — premio ' . ($info['product_name'] ?? ''),
        ];
    }

    /* ── Consumo al crearse el pedido ─────────────────────────────────── */

    public function consume(WC_Order $order): void {
        $client = $this->client();
        if (!$client) {
            return;
        }
        foreach ($order->get_coupon_codes() as $code) {
            if (!self::is_premio_code($code)) {
                continue;
            }
            $code = strtoupper($code);
            $res = $client->consume_premio($code, (string) $order->get_id(), popolo_loyalty_source_slug());
            if (!empty($res['success'])) {
                $order->add_order_note(sprintf('🎁 Popolo Rewards: premio %s canjeado (titular: %s).',
                    $code, $res['partner_name'] ?? '—'));
            } elseif (!empty($res['already_used'])) {
                $order->add_order_note(sprintf('⚠️ Popolo Rewards: el premio %s YA había sido usado en '
                    . 'otro pedido — revisar antes de preparar.', $code));
            } else {
                $order->add_order_note(sprintf('⚠️ Popolo Rewards: no se pudo marcar el premio %s como '
                    . 'usado en Odoo (%s) — revisar.', $code, $res['error'] ?? 'sin respuesta'));
            }
        }
    }

    public function consume_classic($order_id, $posted, $order): void {
        if ($order instanceof WC_Order) {
            $this->consume($order);
        }
    }

    /* ── Aviso en carrito / checkout ─────────────────────────────────── */

    private function flash(string $type, string $text): void {
        if (WC()->session) {
            if (!WC()->session->has_session()) {
                WC()->session->set_customer_session_cookie(true);
            }
            WC()->session->set('popolo_premio_flash', ['type' => $type, 'text' => $text]);
        }
    }

    public function banner(): void {
        if (!function_exists('is_cart') || !(is_cart() || is_checkout()) || !WC()->session) {
            return;
        }
        $flash = WC()->session->get('popolo_premio_flash');
        if ($flash) {
            WC()->session->set('popolo_premio_flash', null);
            $this->print_banner($flash['type'], esc_html($flash['text']));
            return;
        }
        $name = '';
        foreach (WC()->cart ? WC()->cart->get_cart() : [] as $item) {
            $product = $item['data'] ?? null;
            if ($product && self::is_premio_code((string) $product->get_sku())) {
                $name = $product->get_name();
                break;
            }
        }
        if (!$name) {
            return;
        }
        $name = preg_replace('/^Premio:\s*/', '', $name);
        if (is_checkout()) {
            $email = (string) WC()->session->get('popolo_premio_email');
            $html = sprintf('🎁 <strong>Tu premio: %s</strong> sale <strong>S/ 0</strong>. Completa tus datos de entrega.', esc_html($name));
            if ($email) {
                $html .= sprintf(' Usa el correo de tu cuenta Popolo Rewards: <strong>%s</strong>', esc_html($email));
            }
        } else {
            $html = sprintf('🎁 <strong>Tu premio: %s</strong> ya está en tu carrito y sale <strong>S/ 0</strong>. '
                . 'Toca <strong>Ir a pagar</strong> y completa tus datos de entrega. Si quieres, agrega algo más.', esc_html($name));
        }
        $this->print_banner('ok', $html);
    }

    private function print_banner(string $type, string $html): void {
        $bg = $type === 'error' ? '#fdecea' : '#fff4d6';
        $fg = $type === 'error' ? '#8a1c12' : '#5c4100';
        ?>
<div id="popolo-premio-banner" role="status"
     style="margin:12px auto 0;max-width:82.8rem;padding:0 16px;box-sizing:border-box">
  <div style="background:<?php echo $bg; ?>;color:<?php echo $fg; ?>;border-radius:16px;padding:12px 16px;font-size:14px;line-height:1.45">
    <?php echo $html; // ya escapado arriba ?>
  </div>
</div>
<script>
(function () {
  var b = document.getElementById('popolo-premio-banner');
  var h = document.querySelector('body > header, header');
  if (b && h && h.parentNode) { h.parentNode.insertBefore(b, h.nextSibling); }
})();
</script>
        <?php
    }

    /* ── Helpers ──────────────────────────────────────────────────────── */

    private function validate(string $code): array {
        if (isset($this->validated[$code])) {
            return $this->validated[$code];
        }
        $client = $this->client();
        if (!$client) {
            return ['valid' => false];
        }
        $info = $client->validate_premio($code);
        if (!empty($info['valid'])) {
            $this->validated[$code] = $info;
        }
        return $info;
    }

    private function product_id(array $info): int {
        $sku = $info['sku'] ?? '';
        return $sku ? (int) wc_get_product_id_by_sku($sku) : 0;
    }

    private function client(): ?Popolo_API_Client {
        $url = get_option('popolo_loyalty_odoo_url', '');
        $key = get_option('popolo_loyalty_api_key', '');
        return ($url && $key) ? new Popolo_API_Client($url, $key) : null;
    }
}
