import { NextRequest, NextResponse } from 'next/server'
import { readConfig } from '@/lib/config.server'
import { requestOtp, clientIp } from '@/lib/otp.server'

// Paso 1 del registro: valida los datos y manda un código al correo.
// La cuenta NO se crea aquí; se crea recién en /api/register/verify con el código correcto.

const EMAIL_RE  = /^[^@\s]+@[^@\s]+\.[^@\s]+$/
const DOC_TYPES = ['DNI', 'CE', 'Pasaporte']

function str(v: unknown, max = 120) {
  return String(v ?? '').trim().slice(0, max)
}

export async function POST(req: NextRequest) {
  const body = await req.json().catch(() => ({}))
  const data = {
    name:       str(body.name, 60),
    last_name:  str(body.last_name, 60),
    email:      str(body.email, 120).toLowerCase(),
    phone:      str(body.phone, 20),
    birth_date: str(body.birth_date, 10),
    doc_type:   str(body.doc_type, 12),
    doc_number: str(body.doc_number, 20).toUpperCase(),
  }

  if (!data.name || !data.email)         return NextResponse.json({ error: 'El nombre y el correo son obligatorios' }, { status: 400 })
  if (!EMAIL_RE.test(data.email))        return NextResponse.json({ error: 'Correo electrónico inválido' }, { status: 400 })
  if (!DOC_TYPES.includes(data.doc_type) || !data.doc_number)
    return NextResponse.json({ error: 'El tipo y número de documento son obligatorios' }, { status: 400 })
  if (data.doc_type === 'DNI' && !/^\d{8}$/.test(data.doc_number))
    return NextResponse.json({ error: 'El DNI debe tener 8 dígitos' }, { status: 400 })
  if (data.birth_date && !/^\d{4}-\d{2}-\d{2}$/.test(data.birth_date))
    return NextResponse.json({ error: 'Fecha de nacimiento inválida' }, { status: 400 })

  // ¿Ya tiene cuenta? Entonces que inicie sesión (no mandamos código de registro)
  try {
    const odooUrl = readConfig().odoo_url
    const res = await fetch(
      `${odooUrl}/api/loyalty/points-by-email?email=${encodeURIComponent(data.email)}`,
      { headers: { 'X-API-Key': process.env.SYNC_API_KEY || '' }, cache: 'no-store' },
    )
    const info = await res.json()
    if (!res.ok) throw new Error(info.error || `HTTP ${res.status}`)
    if (info.has_card) {
      return NextResponse.json(
        { error: 'Este correo ya tiene una cuenta. ¿Quieres iniciar sesión?', already_registered: true },
        { status: 409 },
      )
    }
  } catch (e) {
    console.error('[register] Odoo lookup error:', e)
    return NextResponse.json({ error: 'No pudimos conectar con el sistema. Intenta de nuevo.' }, { status: 502 })
  }

  const result = await requestOtp(data.email, data.name, {
    purpose: 'register',
    ip:      clientIp(req.headers),
    payload: data,
  })
  if ('error' in result) {
    return NextResponse.json(result, { status: result.error.startsWith('Demasiados') ? 429 : 500 })
  }
  return NextResponse.json(result)
}
