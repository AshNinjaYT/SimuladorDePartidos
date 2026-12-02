import type { RefereeProfile } from '../api'

function initials(name: string) {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .map(n => n[0])
    .join('')
    .slice(0, 2)
    .toUpperCase()
}

function fmtNum(v: number | null | undefined, d = 2) {
  return v == null ? '—' : v.toFixed(d)
}

function CompareRow({
  label,
  refVal,
  leagueVal,
  maxScale,
  unit = '/p',
}: {
  label: string
  refVal: number | null
  leagueVal: number | null
  maxScale: number
  unit?: string
}) {
  const refPct = refVal != null ? Math.min(100, (refVal / maxScale) * 100) : 0
  const lgPct = leagueVal != null ? Math.min(100, (leagueVal / maxScale) * 100) : 0
  return (
    <div className="ref-compare-row">
      <div className="ref-compare-top">
        <span>{label}</span>
        <strong>
          {fmtNum(refVal)}
          {refVal != null && <small>{unit}</small>}
          {leagueVal != null && (
            <em> · Liga {fmtNum(leagueVal)}{unit}</em>
          )}
        </strong>
      </div>
      <div className="ref-compare-bars">
        <div className="ref-bar-track">
          <div className="ref-bar-fill ref" style={{ width: `${refPct}%` }} />
          {leagueVal != null && (
            <span
              className="ref-league-marker"
              style={{ left: `${lgPct}%` }}
              title={`Media liga: ${fmtNum(leagueVal)}`}
            />
          )}
        </div>
      </div>
    </div>
  )
}

export function RefereeModal({
  referee,
  onClose,
}: {
  referee: RefereeProfile
  onClose: () => void
}) {
  const isConfirmed = referee.estado === 'confirmado'
  const profileTone =
    referee.perfil.includes('Tarjetero')
      ? 'strict'
      : referee.perfil === 'Permisivo'
        ? 'lenient'
        : 'neutral'

  const pct = referee.impacto_tarjetas_pct
  const pctStr = `${pct >= 0 ? '+' : ''}${pct.toFixed(1)}%`
  const deltaStr = `${referee.delta_tarjetas_partido >= 0 ? '+' : ''}${referee.delta_tarjetas_partido.toFixed(2)}`

  return (
    <div
      className="ref-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Perfil del árbitro"
      onClick={onClose}
    >
      <div className="ref-modal" onClick={e => e.stopPropagation()}>
        <div className="ref-modal-header">
          <div className="ref-identity">
            <span className="ref-avatar">
              {referee.foto_url ? (
                <img src={referee.foto_url} alt={referee.nombre} referrerPolicy="no-referrer" />
              ) : (
                initials(isConfirmed ? referee.nombre : 'SC')
              )}
            </span>
            <div>
              <h2>{referee.nombre}</h2>
              <p>
                {referee.comite || 'Comité pendiente'}
                {referee.partidos_muestra > 0 && ` · ${referee.partidos_muestra} partidos analizados`}
              </p>
            </div>
          </div>
          <div className="ref-header-right">
            <span className={`ref-profile-badge ${profileTone}`}>{referee.perfil}</span>
            <button type="button" className="drawer-close" aria-label="Cerrar ficha del árbitro" onClick={onClose}>
              x
            </button>
          </div>
        </div>

        <div className="ref-impact-box">
          <div className="ref-impact-head">
            <span>Influencia automática en esta simulación</span>
            <strong>
              {pctStr} tarjetas ({referee.factor_tarjetas.toFixed(2)}x)
            </strong>
          </div>
          <p>{referee.explicacion_impacto}</p>
          <div className="ref-impact-pills">
            <span>Factor tarjetas: <b>{referee.factor_tarjetas.toFixed(3)}x</b></span>
            <span>Factor faltas: <b>{referee.factor_faltas.toFixed(3)}x</b></span>
            <span>Delta esperado: <b>{deltaStr} tarj/partido</b></span>
          </div>
        </div>

        {isConfirmed && referee.partidos_muestra > 0 ? (
          <div className="ref-stats-block">
            <h3>Comparativa vs. Media de LaLiga</h3>
            <CompareRow
              label="Tarjetas totales / partido"
              refVal={referee.tarjetas_totales_por_partido}
              leagueVal={referee.tarjetas_media_liga}
              maxScale={8}
            />
            <CompareRow
              label="Amarillas / partido"
              refVal={referee.amarillas_por_partido}
              leagueVal={null}
              maxScale={7}
            />
            <CompareRow
              label="Rojas / partido"
              refVal={referee.rojas_por_partido}
              leagueVal={null}
              maxScale={1}
            />
            {referee.faltas_por_partido != null && (
              <CompareRow
                label="Faltas pitadas / partido"
                refVal={referee.faltas_por_partido}
                leagueVal={referee.faltas_media_liga}
                maxScale={36}
              />
            )}
            {referee.penaltis_por_partido != null && (
              <CompareRow
                label="Penaltis señalados / partido"
                refVal={referee.penaltis_por_partido}
                leagueVal={null}
                maxScale={1.2}
              />
            )}
          </div>
        ) : (
          <div className="ref-unconfirmed-box">
            <strong>Sin estadísticas aplicadas</strong>
            <p>
              Cuando la RFEF/UEFA publique la designación oficial del partido, el simulador calculará
              automáticamente su perfil disciplinario y ajustará tarjetas y faltas sin intervención manual.
            </p>
          </div>
        )}

        {referee.balance_barca && (
          <div className="ref-barca-history">
            <h3>Historial con el FC Barcelona</h3>
            <p>
              {referee.balance_barca.partidos} partidos ({referee.balance_barca.ganados}V -{' '}
              {referee.balance_barca.empatados}E - {referee.balance_barca.perdidos}D)
            </p>
          </div>
        )}

        <div className="ref-modal-footer">
          <span>Designación: {referee.fuente_designacion}</span>
          <span>Estadísticas: {referee.fuente_estadisticas}</span>
        </div>
      </div>
    </div>
  )
}
