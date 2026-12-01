import fs   from 'fs'
import path from 'path'
import crypto from 'crypto'
import nodemailer from 'nodemailer'

const OTP_PATH   = path.join(process.cwd(), 'data', 'otps.json')
const OTP_TTL_MS = 10 * 60 * 1000   // 10 minutos
const RESEND_MS  = 60 * 1000        // 60 segundos entre reenvíos

const MAX_ATTEMPTS   = 5                 // intentos de código antes de anularlo
const IP_WINDOW_MS   = 60 * 60 * 1000    // ventana para el límite por conexión
const IP_MAX_SENDS   = 5                 // códigos por conexión (IP) por hora
const MAIL_MAX_SENDS = 3                 // códigos por correo por hora

export type OtpPurpose = 'login' | 'register'

interface OtpEntry {
  code:      string
  expires:   number   // ms epoch
  sent_at:   number   // ms epoch
  attempts?: number
  payload?:  Record<string, string>   // datos del registro pendiente (solo 'register')
}

// Registro de envíos (correo e IP) para limitar abusos; vive en memoria del proceso
const sendLog = new Map<string, number[]>()
function recentSends(key: string, now: number): number[] {
  const list = (sendLog.get(key) || []).filter(t => now - t < IP_WINDOW_MS)
  sendLog.set(key, list)
  return list
}
function storeKey(purpose: OtpPurpose, email: string) {
  return purpose === 'login' ? email : `${purpose}:${email}`
}

// ── Almacenamiento en disco ───────────────────────────────────────────────────
function readStore(): Record<string, OtpEntry> {
  try {
    if (fs.existsSync(OTP_PATH)) return JSON.parse(fs.readFileSync(OTP_PATH, 'utf-8'))
  } catch {}
  return {}
}

function writeStore(store: Record<string, OtpEntry>) {
  const dir = path.dirname(OTP_PATH)
  if (!fs.existsSync(dir)) fs.mkdirSync(dir, { recursive: true })
  // Limpiar entradas expiradas antes de guardar
  const now = Date.now()
  const clean: Record<string, OtpEntry> = {}
  for (const [k, v] of Object.entries(store)) {
    if (v.expires > now) clean[k] = v
  }
  fs.writeFileSync(OTP_PATH, JSON.stringify(clean))
}

// ── Mailer ────────────────────────────────────────────────────────────────────
function createTransport() {
  return nodemailer.createTransport({
    host:   process.env.SMTP_HOST || 'email-smtp.us-west-2.amazonaws.com',
    port:   Number(process.env.SMTP_PORT || 587),
    secure: false,
    auth: {
      user: process.env.SMTP_USER,
      pass: process.env.SMTP_PASS,
    },
  })
}

// ── API pública ───────────────────────────────────────────────────────────────
export type OtpRequestResult =
  | { ok: true; resend_wait?: number }
  | { error: string }

export async function requestOtp(
  email: string,
  name = '',
  opts: { purpose?: OtpPurpose; ip?: string; payload?: Record<string, string> } = {},
): Promise<OtpRequestResult> {
  const purpose  = opts.purpose || 'login'
  const key      = storeKey(purpose, email)
  const store    = readStore()
  const now      = Date.now()
  const existing = store[key]

  // Rate limit
  if (existing && now - existing.sent_at < RESEND_MS) {
    const wait = Math.ceil((RESEND_MS - (now - existing.sent_at)) / 1000)
    return { ok: true, resend_wait: wait }
  }

  // Límite por correo y por conexión: evita usar el formulario para bombardear correos ajenos
  const mailSends = recentSends(`mail:${email}`, now)
  const ipSends   = opts.ip ? recentSends(`ip:${opts.ip}`, now) : []
  if (mailSends.length >= MAIL_MAX_SENDS || ipSends.length >= IP_MAX_SENDS) {
    return { error: 'Demasiados intentos. Espera un rato y vuelve a intentarlo.' }
  }

  const code = crypto.randomInt(0, 1_000_000).toString().padStart(6, '0')
  store[key] = { code, expires: now + OTP_TTL_MS, sent_at: now, attempts: 0, payload: opts.payload }
  writeStore(store)
  mailSends.push(now)
  if (opts.ip) ipSends.push(now)

  const first = (name || email).split(/[\s@]/)[0]
  const from  = process.env.SMTP_FROM || 'Popolo Rewards <noreply@popolopizza.com>'

  try {
    const transport = createTransport()
    await transport.sendMail({
      from,
      to:      email,
      subject: purpose === 'register'
        ? `${code} — confirma tu correo en Popolo Rewards`
        : `${code} — tu código de acceso Popolo Rewards`,
      html: `
<div style="font-family:-apple-system,Helvetica,sans-serif;max-width:480px;margin:0 auto;padding:32px;background:#ffffff">
  <p style="color:#ff4a4a;font-weight:900;font-size:18px;margin:0 0 24px 0">Popolo Rewards</p>
  <p style="color:#222;margin:0 0 8px 0">Hola ${first},</p>
  <p style="color:#444;margin:0 0 24px 0">${purpose === 'register' ? 'Para terminar de crear tu cuenta, ingresa este código:' : 'Tu código de acceso es:'}</p>
  <div style="background:#f5f5f7;border-radius:14px;padding:28px;text-align:center;margin:0 0 24px 0">
    <span style="font-size:42px;font-weight:900;letter-spacing:14px;color:#ff4a4a;font-family:monospace">${code}</span>
  </div>
  <p style="color:#666;font-size:13px;margin:0 0 6px 0">⏱ Válido por 10 minutos.</p>
  <p style="color:#aaa;font-size:12px;margin:0">Si no solicitaste este código, ignora este mensaje.</p>
</div>`,
      text: `${purpose === 'register' ? 'Tu código para crear tu cuenta Popolo Rewards' : 'Tu código de acceso Popolo Rewards'} es: ${code}\n\nVálido por 10 minutos.`,
    })
    return { ok: true }
  } catch (err) {
    console.error('[OTP] email send error:', err)
    return { error: 'No se pudo enviar el correo. Intenta de nuevo.' }
  }
}

export type OtpVerifyResult =
  | { ok: true; payload?: Record<string, string> }
  | { error: string }

export function verifyOtp(email: string, code: string, purpose: OtpPurpose = 'login'): OtpVerifyResult {
  const key     = storeKey(purpose, email)
  const store   = readStore()
  const entry   = store[key]
  if (!entry)                          return { error: 'Código inválido o expirado' }
  if (Date.now() > entry.expires)      { delete store[key]; writeStore(store); return { error: 'El código expiró. Solicita uno nuevo.' } }
  if (entry.code !== String(code).trim()) {
    entry.attempts = (entry.attempts || 0) + 1
    if (entry.attempts >= MAX_ATTEMPTS) {
      delete store[key]; writeStore(store)
      return { error: 'Demasiados intentos. Solicita un código nuevo.' }
    }
    writeStore(store)
    return { error: 'Código incorrecto' }
  }

  delete store[key]   // uso único
  writeStore(store)
  return { ok: true, payload: entry.payload }
}

// IP real del cliente (detrás de nginx)
export function clientIp(headers: Headers): string {
  return (headers.get('x-real-ip') || headers.get('x-forwarded-for') || '').split(',')[0].trim()
}
