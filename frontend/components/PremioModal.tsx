'use client'
/**
 * Canje del premio web (decisión de Carlos 2026-12-02): el cliente elige
 * la pizza y la sede AQUÍ, se le descuentan los puntos y el botón lo lleva
 * a la tienda de esa sede con la pizza ya en el carrito y el cupón puesto.
 * En caja no se canjea (anti-robo); ver /api/loyalty/premio-* en Odoo.
 */
import { useEffect, useState } from 'react'
import { X, Loader2, AlertCircle, Check, Pizza, MapPin, ChevronRight } from 'lucide-react'
import { odoo } from '@/lib/odoo'
import { getToken } from '@/lib/auth'
import type { Reward, PremioOptions } from '@/lib/types'

interface Props {
  reward: Reward
  onClose: () => void
  onRedeemed: (remainingPoints: number) => void
}

type Stage = 'loading' | 'pick' | 'sending' | 'error'

export default function PremioModal({ reward, onClose, onRedeemed }: Props) {
  const [stage,   setStage]   = useState<Stage>('loading')
  const [opts,    setOpts]    = useState<PremioOptions | null>(null)
  const [product, setProduct] = useState<number | null>(null)
  const [sede,    setSede]    = useState<string | null>(null)
  const [error,   setError]   = useState('')

  useEffect(() => {
    odoo.premioOptions(getToken()!, reward.id)
      .then(o => {
        setOpts(o)
        setSede(o.default_sede)
        setStage('pick')
      })
      .catch(e => { setError(e.message || 'No se pudo cargar el premio'); setStage('error') })
  }, [reward.id])

  async function handleRedeem() {
    if (!product || !sede) return
    setStage('sending')
    try {
      const res = await odoo.premioRedeem(getToken()!, reward.id, product, sede)
      onRedeemed(res.points_remaining)
      if (res.premio.url) {
        window.location.href = res.premio.url
      } else {
        onClose()
      }
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Error al canjear')
      setStage('error')
    }
  }

  const chosen = opts?.products.find(p => p.id === product)

  return (
    <div className="fixed inset-0 z-50 flex items-end md:items-center justify-center">
      <div className="absolute inset-0 backdrop-blur-sm"
           style={{ background: 'rgba(0,0,0,0.5)' }}
           onClick={stage === 'sending' ? undefined : onClose} />

      <div className="relative w-full md:max-w-md animate-bounce-in rounded-t-3xl md:rounded-3xl
                      p-6 md:mx-4 max-h-[92vh] overflow-y-auto"
           style={{ background: 'var(--bg)' }}>

        {stage !== 'sending' && (
          <button onClick={onClose} aria-label="Cerrar"
            className="absolute top-4 right-4 w-8 h-8 rounded-xl neo-sm flex items-center justify-center"
            style={{ color: 'var(--fg-muted)' }}>
            <X size={16} />
          </button>
        )}

        {stage === 'loading' && (
          <div className="flex justify-center py-12">
            <Loader2 size={28} className="animate-spin" style={{ color: 'var(--accent)' }} />
          </div>
        )}

        {stage === 'pick' && opts && (
          <div className="space-y-5 pt-1">
            <div>
              <p className="text-xs font-semibold uppercase tracking-wider" style={{ color: 'var(--fg-muted)' }}>
                Canjear {reward.required_points} puntos
              </p>
              <h2 className="text-lg font-bold mt-1 tracking-tight" style={{ color: 'var(--fg)' }}>
                {reward.name}
              </h2>
            </div>

            {/* 1. Pizza */}
            <section>
              <p className="text-sm font-semibold mb-2" style={{ color: 'var(--fg)' }}>1. Elige tu pizza</p>
              <div className="grid grid-cols-3 gap-2">
                {opts.products.map(p => {
                  const on = p.id === product
                  return (
                    <button key={p.id} onClick={() => setProduct(p.id)}
                      className={`rounded-2xl p-2 text-left transition-all ${on ? 'neo-inset' : 'neo-sm'}`}
                      style={on ? { outline: '2px solid var(--accent)' } : {}}
                      aria-pressed={on}>
                      <div className="aspect-square rounded-xl overflow-hidden neo-inset-sm flex items-center justify-center">
                        {p.image
                          ? <img src={p.image} alt="" className="w-full h-full object-cover" />
                          : <Pizza size={28} style={{ color: 'var(--fg-subtle)' }} />}
                      </div>
                      <p className="text-xs font-semibold mt-1.5 leading-tight" style={{ color: 'var(--fg)' }}>
                        {p.name.replace(/^Premio: Pizza /, '').replace(/ Familiar 40CM$/, '')}
                      </p>
                    </button>
                  )
                })}
              </div>
            </section>

            {/* 2. Sede */}
            {opts.sedes.length > 0 && (
              <section>
                <p className="text-sm font-semibold mb-2" style={{ color: 'var(--fg)' }}>2. ¿De qué local lo pides?</p>
                <div className="flex flex-wrap gap-2">
                  {opts.sedes.map(s => {
                    const on = s.key === sede
                    return (
                      <button key={s.key} onClick={() => setSede(s.key)}
                        className={`rounded-xl px-3 py-2 text-xs font-semibold flex items-center gap-1.5 ${on ? 'neo-inset' : 'neo-sm'}`}
                        style={{ color: on ? 'var(--accent)' : 'var(--fg)' }}
                        aria-pressed={on}>
                        <MapPin size={13} /> {s.name}
                      </button>
                    )
                  })}
                </div>
              </section>
            )}

            <div className="neo-inset rounded-2xl px-4 py-3 text-xs leading-relaxed" style={{ color: 'var(--fg-muted)' }}>
              Te llevamos a la tienda con tu pizza{chosen ? <> <b style={{ color: 'var(--fg)' }}>{chosen.name.replace(/^Premio: /, '')}</b></> : ''} ya en el carrito a <b style={{ color: 'var(--fg)' }}>S/ 0</b>.
              Solo completas tus datos de entrega. Tienes <b style={{ color: 'var(--fg)' }}>{opts.days} días</b> para usarlo;
              si no, tus puntos vuelven a tu cuenta.
            </div>

            <button onClick={handleRedeem} disabled={!product || !sede}
              className="w-full neo-btn-accent rounded-2xl py-4 text-white font-bold text-sm
                         flex items-center justify-center gap-1 disabled:opacity-40">
              {product ? <>Canjear e ir a la tienda <ChevronRight size={15} /></> : 'Elige tu pizza'}
            </button>
          </div>
        )}

        {stage === 'sending' && (
          <div className="flex flex-col items-center py-10 gap-3 text-center">
            <Check size={28} style={{ color: '#4ade80' }} />
            <p className="text-sm font-semibold" style={{ color: 'var(--fg)' }}>¡Listo! Te llevamos a la tienda…</p>
            <Loader2 size={20} className="animate-spin" style={{ color: 'var(--accent)' }} />
          </div>
        )}

        {stage === 'error' && (
          <div className="space-y-4 pt-1">
            <div className="flex items-center gap-3">
              <div className="w-9 h-9 rounded-xl neo-inset-sm flex items-center justify-center flex-shrink-0">
                <AlertCircle size={16} style={{ color: 'var(--accent)' }} />
              </div>
              <div>
                <p className="text-sm font-bold" style={{ color: 'var(--fg)' }}>No se pudo canjear</p>
                <p className="text-xs mt-0.5" style={{ color: 'var(--accent)' }}>{error}</p>
              </div>
            </div>
            <button onClick={onClose} className="w-full neo-btn rounded-2xl py-3.5 text-sm font-semibold"
                    style={{ color: 'var(--fg)' }}>
              Cerrar
            </button>
          </div>
        )}
      </div>
    </div>
  )
}
