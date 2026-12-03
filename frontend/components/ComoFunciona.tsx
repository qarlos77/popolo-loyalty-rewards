import Link from 'next/link'
import { PROGRAMA } from '@/lib/programa'

/** Reglas del programa en 3 líneas (inicio, registro y premios). */
export default function ComoFunciona({ compact = false }: { compact?: boolean }) {
  const items = [
    { icon: '🍕', text: <>Ganas <b>1 punto por cada S/ {PROGRAMA.solesPorPunto}</b> de compra</> },
    { icon: '🎁', text: <><b>{PROGRAMA.puntosBienvenida} puntos de regalo</b> al inscribirte</> },
    { icon: '⭐', text: <>Con <b>{PROGRAMA.puntosPremio} puntos</b> canjeas {PROGRAMA.premio} gratis</> },
  ]
  return (
    <div className={compact ? 'space-y-2 text-left' : 'space-y-3 text-left'}>
      {items.map(item => (
        <div key={item.icon}
             className={`neo-sm rounded-2xl flex items-center gap-3 ${compact ? 'p-3' : 'p-3.5'}`}>
          <span className="text-lg">{item.icon}</span>
          <span className="text-xs leading-snug" style={{ color: 'var(--fg-muted)' }}>{item.text}</span>
        </div>
      ))}
      <p className="text-center text-[11px] pt-1" style={{ color: 'var(--fg-subtle)' }}>
        Máximo {PROGRAMA.comprasConPuntosPorDia} compras con puntos por día ·{' '}
        <Link href="/terminos" className="underline">Términos y condiciones</Link>
      </p>
    </div>
  )
}
