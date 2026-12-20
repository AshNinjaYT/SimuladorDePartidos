import { useState } from 'react'
import type { ScoutAnalysisData } from '../api'

function Crest({ src, name }: { src?: string; name: string }) {
  const [failed, setFailed] = useState(false)
  if (src && !failed) {
    return <img src={src} alt={name} className="sp-crest-img" onError={() => setFailed(true)} />
  }
  const letters = name.split(/\s+/).filter(Boolean).map(w => w[0]).join('').slice(0, 3).toUpperCase()
  return <span className="sp-crest-fallback">{letters || 'FC'}</span>
}

export function ScoutDuelPanel({ scout }: { scout: ScoutAnalysisData | null }) {
  const [homeMode, setHomeMode] = useState<'attack' | 'defense'>('attack')
  const [awayMode, setAwayMode] = useState<'attack' | 'defense'>('attack')

  if (!scout) {
    return <div className="sp-card sp-empty-panel">Cargando comparativa de equipos y cara a cara…</div>
  }

  const hMetrics = scout.team_rankings.home[homeMode]
  const aMetrics = scout.team_rankings.away[awayMode]
  const rowsCount = Math.max(hMetrics.length, aMetrics.length)

  const hWins = scout.h2h.filter(m => m.winner === 'home').length
  const draws = scout.h2h.filter(m => m.winner === 'draw').length
  const aWins = scout.h2h.filter(m => m.winner === 'away').length
  const avgGoals = scout.h2h.length
    ? scout.h2h.reduce((acc, m) => acc + m.goals_for + m.goals_against, 0) / scout.h2h.length
    : 0
  const avgCorners = scout.h2h.length
    ? scout.h2h.reduce((acc, m) => acc + m.corners_for + m.corners_against, 0) / scout.h2h.length
    : 0
  const bttsPct = scout.h2h.length
    ? Math.round((scout.h2h.filter(m => m.goals_for >= 1 && m.goals_against >= 1).length / scout.h2h.length) * 100)
    : 0

  const rankClass = (rank: number, total: number) => {
    if (!rank) return ''
    if (rank <= 6) return 'rank-good'
    if (rank >= Math.max(8, total - 5)) return 'rank-bad'
    return ''
  }

  return (
    <div className="sp-duel-stack">
      <div className="sp-card sp-duel-card">
        <div className="sp-duel-header">
          <div>
            <h3>Clasificación de equipos</h3>
            <small>Ranking por partido en LaLiga ({rowsCount ? `${hMetrics[0]?.total_teams || 20} clubes` : '—'})</small>
          </div>
          <div className="sp-duel-toggles">
            <div className="sp-duel-team-toggle">
              <Crest src={scout.home_logo} name={scout.home_team} />
              <span>{scout.home_team}</span>
              <div className="sp-seg-lime">
                <button type="button" className={homeMode === 'attack' ? 'active' : ''} onClick={() => setHomeMode('attack')}>Ataque</button>
                <button type="button" className={homeMode === 'defense' ? 'active' : ''} onClick={() => setHomeMode('defense')}>Defensa</button>
              </div>
            </div>
            <div className="sp-duel-team-toggle">
              <Crest src={scout.away_logo} name={scout.away_team} />
              <span>{scout.away_team}</span>
              <div className="sp-seg-lime">
                <button type="button" className={awayMode === 'attack' ? 'active' : ''} onClick={() => setAwayMode('attack')}>Ataque</button>
                <button type="button" className={awayMode === 'defense' ? 'active' : ''} onClick={() => setAwayMode('defense')}>Defensa</button>
              </div>
            </div>
          </div>
        </div>

        {rowsCount ? (
          <table className="sp-rank-table">
            <thead>
              <tr>
                <th>Promedio</th>
                <th>Posición</th>
                <th>Métrica</th>
                <th>Posición</th>
                <th>Promedio</th>
              </tr>
            </thead>
            <tbody>
              {Array.from({ length: rowsCount }).map((_, idx) => {
                const hm = hMetrics[idx]
                const am = aMetrics[idx]
                return (
                  <tr key={idx}>
                    <td className="num">{hm ? hm.avg.toFixed(2) : '—'}</td>
                    <td className={`rank ${hm ? rankClass(hm.rank, hm.total_teams) : ''}`}>
                      {hm ? `#${hm.rank}` : '—'}
                    </td>
                    <td className="metric-col">
                      <span>{hm?.label || am?.label || ''}</span>
                      {am && hm && hm.label !== am.label && <small> / {am.label}</small>}
                    </td>
                    <td className={`rank ${am ? rankClass(am.rank, am.total_teams) : ''}`}>
                      {am ? `#${am.rank}` : '—'}
                    </td>
                    <td className="num">{am ? am.avg.toFixed(2) : '—'}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        ) : (
          <p className="sp-muted-note">Uno de los equipos no pertenece al campeonato actual de LaLiga para ranking relativo.</p>
        )}
      </div>

      <div className="sp-card sp-duel-card">
        <div className="sp-duel-header">
          <div>
            <h3>Enfrentamientos anteriores</h3>
            <small>{scout.h2h.length} partidos directos registrados</small>
          </div>
        </div>

        <div className="sp-h2h-counters">
          <div className="sp-wdl-box">
            <strong>{hWins}</strong>
            <span>Victorias {scout.home_team}</span>
          </div>
          <div className="sp-wdl-box">
            <strong>{draws}</strong>
            <span>Empates</span>
          </div>
          <div className="sp-wdl-box">
            <strong>{aWins}</strong>
            <span>Victorias {scout.away_team}</span>
          </div>
        </div>

        <div className="sp-h2h-kpis">
          <div><small>Promedio de goles</small><b>{avgGoals.toFixed(2)}</b></div>
          <div><small>Promedio de córners</small><b>{avgCorners.toFixed(2)}</b></div>
          <div><small>Ambos marcan %</small><b>{bttsPct}%</b></div>
        </div>

        {scout.h2h.length ? (
          <div className="sp-h2h-cards">
            {[...scout.h2h].reverse().map((m, idx) => (
              <div key={`${m.date_iso}-${idx}`} className="sp-h2h-full-row">
                <span className="sp-h2h-dt">{m.date_iso}</span>
                <div className="sp-h2h-teams">
                  <b>{m.match_home}</b>
                  <span className="sp-h2h-sc">{m.match_home_score} – {m.match_away_score}</span>
                  <b>{m.match_away}</b>
                </div>
                <span className="sp-h2h-meta-chips">
                  Tiros {m.shots_for + m.shots_against} · Córners {m.corners_for + m.corners_against} · Tarj {m.cards_for + m.cards_against}
                </span>
              </div>
            ))}
          </div>
        ) : (
          <p className="sp-muted-note">No hay enfrentamientos directos en las temporadas cargadas.</p>
        )}
      </div>
    </div>
  )
}

export function ScoutStandingsPanel({ scout }: { scout: ScoutAnalysisData | null }) {
  const [mode, setMode] = useState<'all' | 'home' | 'away'>('all')

  if (!scout) {
    return <div className="sp-card sp-empty-panel">Cargando clasificación de LaLiga…</div>
  }

  const rows = scout.standings[mode] || []

  const zoneColor = (rank: number) => {
    if (rank <= 4) return 'zone-ucl'
    if (rank === 5 || rank === 6) return 'zone-uel'
    if (rank === 7) return 'zone-uecl'
    if (rank >= 18) return 'zone-rel'
    return ''
  }

  return (
    <div className="sp-card sp-standings-card">
      <div className="sp-standings-head">
        <div>
          <h3>Clasificación LaLiga</h3>
          <small>Temporada actual · local / visitante</small>
        </div>
        <div className="sp-seg-lime">
          <button type="button" className={mode === 'all' ? 'active' : ''} onClick={() => setMode('all')}>Todos</button>
          <button type="button" className={mode === 'home' ? 'active' : ''} onClick={() => setMode('home')}>Local</button>
          <button type="button" className={mode === 'away' ? 'active' : ''} onClick={() => setMode('away')}>Visitante</button>
        </div>
      </div>

      <div className="sp-table-scroll">
        <table className="sp-standings-table">
          <thead>
            <tr>
              <th>#</th>
              <th>Equipo</th>
              <th>PJ</th>
              <th>G</th>
              <th>E</th>
              <th>P</th>
              <th>GF:GC</th>
              <th>DG</th>
              <th>Forma</th>
              <th>Pts</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(r => {
              const isMatchTeam = r.team === scout.home_team || r.team === scout.away_team
              return (
                <tr key={r.team} className={isMatchTeam ? 'match-team-row' : ''}>
                  <td><span className={`sp-rank-pill ${zoneColor(r.rank)}`}>{r.rank}</span></td>
                  <td>
                    <div className="sp-st-team">
                      <Crest src={r.logo_url} name={r.team} />
                      <span>{r.team}</span>
                    </div>
                  </td>
                  <td>{r.pj}</td>
                  <td>{r.g}</td>
                  <td>{r.e}</td>
                  <td>{r.p}</td>
                  <td>{r.gf}:{r.gc}</td>
                  <td className={r.dg > 0 ? 'txt-green' : r.dg < 0 ? 'txt-red' : ''}>{r.dg > 0 ? `+${r.dg}` : r.dg}</td>
                  <td>
                    <div className="sp-form-dots">
                      {r.form.map((f, i) => <i key={i} className={`dot-${f}`} title={f} />)}
                    </div>
                  </td>
                  <td className="pts-col">{r.pts}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      <div className="sp-zones-legend">
        <span><i className="zone-ucl" />Champions League (1–4)</span>
        <span><i className="zone-uel" />Europa League (5–6)</span>
        <span><i className="zone-uecl" />Conference League (7)</span>
        <span><i className="zone-rel" />Descenso (18–20)</span>
      </div>
    </div>
  )
}
