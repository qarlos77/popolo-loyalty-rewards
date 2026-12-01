import { NextRequest, NextResponse } from 'next/server'
import { readConfig } from '@/lib/config.server'
import { verifyOtp } from '@/lib/otp.server'

// Paso 2 del registro: con el código correcto se crea la cuenta en Odoo
// (contacto + tarjeta + puntos de bienvenida + cupón) usando la llave del servidor.

export async function POST(req: NextRequest) {
  const { email, code } = await req.json().catch(() => ({}))
  if (!email || !code) {
    return NextResponse.json({ error: 'correo y código requeridos' }, { status: 400 })
  }

  const check = verifyOtp(String(email).trim().toLowerCase(), String(code), 'register')
  if ('error' in check)  return NextResponse.json(check, { status: 400 })
  if (!check.payload)    return NextResponse.json({ error: 'Código inválido o expirado' }, { status: 400 })

  const payload: Record<string, string> = {}
  for (const [k, v] of Object.entries(check.payload)) if (v) payload[k] = v

  try {
    const odooUrl = readConfig().odoo_url
    const res = await fetch(`${odooUrl}/api/loyalty/self-register`, {
      method:  'POST',
      headers: { 'Content-Type': 'application/json', 'X-API-Key': process.env.SYNC_API_KEY || '' },
      body:    JSON.stringify(payload),
      cache:   'no-store',
    })
    const data = await res.json()
    return NextResponse.json(data, { status: res.status })
  } catch {
    return NextResponse.json({ error: 'Error al conectar con el sistema' }, { status: 502 })
  }
}
