import Link from 'next/link'
import { ArrowLeft } from 'lucide-react'
import { PROGRAMA as P } from '@/lib/programa'

export const metadata = { title: 'Términos y condiciones · Popolo Rewards' }

const secciones: { titulo: string; puntos: React.ReactNode[] }[] = [
  {
    titulo: '1. Quién participa',
    puntos: [
      'Popolo Rewards es el programa de puntos de Popolo Pizza. Participa toda persona que se registre en rewards.popolopizza.com o que marque «Deseo unirme a Popolo Rewards» al comprar en popolopizza.com, con un correo válido.',
      'Cada persona puede tener una sola cuenta. La cuenta es personal.',
    ],
  },
  {
    titulo: '2. Cómo se ganan puntos',
    puntos: [
      <>Ganas <b>1 punto por cada S/ {P.solesPorPunto}</b> de compra pagada en nuestros locales o en popolopizza.com.</>,
      <>Los puntos son enteros y se redondean hacia abajo. Por ejemplo, una compra de S/ 39 suma 3 puntos.</>,
      'En el local, muestra tu tarjeta de Popolo Rewards al cajero antes de pagar. En la web, compra con el mismo correo de tu cuenta.',
      <>Al registrarte por primera vez recibes <b>{P.puntosBienvenida} puntos de bienvenida</b>, una sola vez.</>,
    ],
  },
  {
    titulo: '3. Límite de compras por día',
    puntos: [
      <>Cada cuenta suma puntos en <b>máximo {P.comprasConPuntosPorDia} compras por día</b>, contando juntas las compras en los locales y en la web.</>,
      <>Desde la compra número {P.comprasConPuntosPorDia + 1} del mismo día, la compra es válida pero no suma puntos. El día se cuenta en hora de Lima, de 00:00 a 23:59.</>,
    ],
  },
  {
    titulo: '4. Premio',
    puntos: [
      <>Con <b>{P.puntosPremio} puntos</b> canjeas {P.premio}: {P.sabores.join(', ')}.</>,
      <>El premio <b>se canjea solo por la web</b>: lo eliges en rewards.popolopizza.com y te llevamos a popolopizza.com con la pizza en el carrito a S/ 0. No se canjea en caja.</>,
      'El delivery, si lo pides, se cobra aparte con la tarifa normal.',
      <>El premio es de un solo uso y solo vale con el correo de tu cuenta. Tienes <b>{P.diasPremio} días</b> para usarlo; si no lo usas, tus puntos vuelven a tu cuenta.</>,
    ],
  },
  {
    titulo: '5. Ofertas y comunicaciones',
    puntos: [
      'Al unirte a Popolo Rewards aceptas recibir ofertas y promociones de Popolo Pizza por correo y WhatsApp. Es una condición para participar en el programa.',
      'Puedes dejar de recibirlas cuando quieras, con el enlace de baja de cada correo o escribiéndonos. Al hacerlo, tu cuenta deja de participar en Popolo Rewards.',
    ],
  },
  {
    titulo: '6. Condiciones generales',
    puntos: [
      'Los puntos no tienen valor en dinero: no se cambian por efectivo ni se transfieren a otra cuenta.',
      'Popolo Pizza puede anular los puntos obtenidos de forma indebida y suspender las cuentas que se usen para hacer trampa.',
      'Popolo Pizza puede cambiar estas condiciones. Los cambios se publican en esta página con su fecha.',
    ],
  },
]

export default function TerminosPage() {
  return (
    <div className="min-h-screen px-5 pt-10 pb-16 max-w-2xl mx-auto">
      <Link href="/" className="inline-flex items-center gap-1.5 text-xs font-semibold"
            style={{ color: 'var(--fg-muted)' }}>
        <ArrowLeft size={14} /> Volver
      </Link>
      <h1 className="text-2xl font-bold tracking-tight mt-5" style={{ color: 'var(--fg)' }}>
        Términos y condiciones
      </h1>
      <p className="text-xs mt-1" style={{ color: 'var(--fg-subtle)' }}>
        Popolo Rewards · Actualizado el {P.terminosActualizados}
      </p>

      <div className="mt-8 space-y-6">
        {secciones.map(s => (
          <section key={s.titulo} className="neo-sm rounded-2xl p-5">
            <h2 className="text-sm font-bold" style={{ color: 'var(--fg)' }}>{s.titulo}</h2>
            <ul className="mt-3 space-y-2 list-disc pl-4">
              {s.puntos.map((t, i) => (
                <li key={i} className="text-sm leading-relaxed" style={{ color: 'var(--fg-muted)' }}>{t}</li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </div>
  )
}
