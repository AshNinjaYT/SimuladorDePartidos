import { useEffect, useMemo, useState } from 'react'
import type { AnalyzeLineupData, LineupProfilePlayer, LineupProfileTeam } from '../api'

function initials(name: string) {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map(s => s[0]).join('').toUpperCase() || '?'
}

function Avatar({ src, name, fallback, className = '' }: { src?: string | null; name: string; fallback: string; className?: string }) {
  const [failed, setFailed] = useState(false)
  useEffect(() => setFailed(false), [src])
  if (!src || !src.startsWith('http') || failed) {
    return <span className={`sp-av-fallback ${className}`} aria-label={name}>{fallback}</span>
  }
  return <img src={src} alt={name} className={className} referrerPolicy="no-referrer" onError={() => setFailed(true)} />
}

function groupByLines(starters: LineupProfilePlayer[], formation: string): LineupProfilePlayer[][] {
  if (!starters.length) return []
  const hasExplicit = starters.every(p => p.line_index != null)
  if (hasExplicit) {
    const map = new Map<number, LineupProfilePlayer[]>()
    for (const p of starters) {
      const idx = p.line_index ?? 0
      const list = map.get(idx) || []
      list.push(p)
      map.set(idx, list)
    }
    return [...map.entries()]
      .sort((a, b) => a[0] - b[0])
      .map(([, list]) => [...list].sort((a, b) => (a.slot_ratio ?? 0.5) - (b.slot_ratio ?? 0.5)))
  }
  const counts = [1, ...(formation || '4-3-3').split('-').map(n => Number(n)).filter(n => n > 0)]
  const rows: LineupProfilePlayer[][] = []
  let cursor = 0
  for (const c of counts) {
    if (cursor >= starters.length) break
    rows.push(starters.slice(cursor, cursor + c))
    cursor += c
  }
  if (cursor < starters.length) rows.push(starters.slice(cursor))
  return rows
}

function statusMeta(estado: string): { label: string; cls: string } {
  if (estado === 'titular') return { label: 'Titular', cls: 'is-starter' }
  if (estado === 'suplente') return { label: 'Suplente', cls: 'is-sub' }
  if (estado === 'lesionado') return { label: 'Lesionado', cls: 'is-out' }
  if (estado === 'sancionado') return { label: 'Sancionado', cls: 'is-out' }
  if (estado === 'duda') return { label: 'Duda', cls: 'is-doubt' }
  return { label: 'Plantilla', cls: 'is-squad' }
}

function playerKey(p: LineupProfilePlayer) {
  return `${p.team_id}::${p.id}::${p.nombre}`
}

export function AnalyzeLineupPanel({
  data,
  loading,
  error,
  onRetry,
}: {
  data: AnalyzeLineupData | null
  loading: boolean
  error: string
  onRetry: () => void
}) {
  const [pitchView, setPitchView] = useState<'ambos' | 'barca' | 'rival'>('ambos')
  const [selectedKey, setSelectedKey] = useState<string>('')
  const [dirTeam, setDirTeam] = useState<'ambos' | 'barca' | 'rival'>('ambos')
  const [dirStatus, setDirStatus] = useState<'todos' | 'titular' | 'suplente' | 'baja'>('todos')
  const [dirQuery, setDirQuery] = useState('')

  const allPlayers = useMemo(() => data?.all_players || [], [data])

  const selectedPlayer = useMemo(() => {
    if (!allPlayers.length) return null
    return allPlayers.find(p => playerKey(p) === selectedKey) || data?.barca.titulares[0] || allPlayers[0] || null
  }, [allPlayers, selectedKey, data])

  useEffect(() => {
    if (data && !allPlayers.some(p => playerKey(p) === selectedKey)) {
      const first = data.barca.titulares[0] || allPlayers[0]
      if (first) setSelectedKey(playerKey(first))
    }
  }, [data, allPlayers, selectedKey])

  const directoryPlayers = useMemo(() => {
    const q = dirQuery.trim().toLocaleLowerCase('es')
    return allPlayers.filter(p => {
      if (dirTeam === 'barca' && p.team_id !== data?.barca.id) return false
      if (dirTeam === 'rival' && p.team_id !== data?.rival.id) return false
      if (dirStatus === 'titular' && p.estado !== 'titular') return false
      if (dirStatus === 'suplente' && p.estado !== 'suplente') return false
      if (dirStatus === 'baja' && !['lesionado', 'sancionado', 'duda'].includes(p.estado)) return false
      if (q && !`${p.nombre} ${p.short_name} ${p.posicion} ${p.jersey}`.toLocaleLowerCase('es').includes(q)) return false
      return true
    })
  }, [allPlayers, dirTeam, dirStatus, dirQuery, data])

  const selectAndFocus = (p: LineupProfilePlayer) => {
    setSelectedKey(playerKey(p))
  }

  if (loading && !data) {
    return (
      <div className="sp-card sp-loading-card">
        <span>Cargando alineaciones y perfiles de jugadores…</span>
      </div>
    )
  }
  if (error && !data) {
    return (
      <div className="sp-card sp-loading-card">
        <span>{error}</span>
        <button type="button" className="button secondary" onClick={onRetry}>Reintentar</button>
      </div>
    )
  }
  if (!data) {
    return (
      <div className="sp-card sp-loading-card">
        <span>Selecciona un partido para ver la alineación y los perfiles de ambos equipos.</span>
      </div>
    )
  }

  const topTeam: LineupProfileTeam = data.barca_local ? data.barca : data.rival
  const bottomTeam: LineupProfileTeam = data.barca_local ? data.rival : data.barca
  const teamsOnPitch: Array<{ team: LineupProfileTeam; reversed: boolean }> =
    pitchView === 'barca'
      ? [{ team: data.barca, reversed: false }]
      : pitchView === 'rival'
        ? [{ team: data.rival, reversed: false }]
        : [
            { team: topTeam, reversed: false },
            { team: bottomTeam, reversed: true },
          ]

  const stMeta = selectedPlayer ? statusMeta(selectedPlayer.estado) : null

  return (
    <section className="sp-lu-wrap">
      <div className="sp-lu-grid">
        {/* Left: Pitch with clickable players */}
        <div className="sp-card sp-lu-pitch-card">
          <div className="sp-lu-head">
            <div>
              <h3>Alineaciones del partido</h3>
              <p>
                {data.alineacion_estado === 'confirmada' ? 'Alineación confirmada' : 'Alineación probable'}
                {data.alineacion_fuente ? ` · ${data.alineacion_fuente}` : ''} · Pulsa un jugador para ver su perfil
              </p>
            </div>
            <div className="sp-lu-toggle">
              {([['ambos', 'Ambos XI'], ['barca', 'Solo Barça'], ['rival', 'Solo Rival']] as const).map(([v, label]) => (
                <button key={v} type="button" className={pitchView === v ? 'active' : ''} onClick={() => setPitchView(v)}>
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className={`sp-lu-pitch ${pitchView !== 'ambos' ? 'single' : ''}`}>
            <div className="sp-lu-pitch-lines" aria-hidden="true">
              <i className="halfway" />
              <i className="circle" />
              <i className="box top" />
              <i className="box bottom" />
            </div>

            {teamsOnPitch.map(({ team, reversed }) => {
              const lines = groupByLines(team.titulares, team.formacion)
              const orderedLines = reversed ? [...lines].reverse() : lines
              return (
                <div key={team.id} className={`sp-lu-half ${reversed ? 'bottom' : 'top'}`}>
                  <div className="sp-lu-team-tag">
                    <Avatar src={team.logo_url} name={team.nombre} fallback={initials(team.nombre)} className="sp-lu-tag-logo" />
                    <span>{team.nombre}</span>
                    <b>{team.formacion || 'XI'}</b>
                  </div>
                  <div className="sp-lu-lines">
                    {orderedLines.map((row, rIdx) => (
                      <div key={rIdx} className="sp-lu-row">
                        {row.map(p => {
                          const isSel = selectedPlayer && playerKey(p) === playerKey(selectedPlayer)
                          return (
                            <button
                              key={playerKey(p)}
                              type="button"
                              className={`sp-lu-node ${isSel ? 'selected' : ''}`}
                              onClick={() => selectAndFocus(p)}
                              title={`${p.nombre} · ${p.posicion}`}
                            >
                              <span className="sp-lu-av-box">
                                <Avatar src={p.headshot_url} name={p.nombre} fallback={p.jersey || initials(p.nombre)} className="sp-lu-av" />
                                {p.jersey && <em className="sp-lu-num">{p.jersey}</em>}
                              </span>
                              <span className="sp-lu-name">{p.short_name}</span>
                            </button>
                          )
                        })}
                      </div>
                    ))}
                  </div>
                </div>
              )
            })}
          </div>
        </div>

        {/* Right: Active Player Profile */}
        <aside className="sp-card sp-profile-card">
          {selectedPlayer ? (
            <>
              <div className="sp-prof-head">
                <div className="sp-prof-photo">
                  <Avatar
                    src={selectedPlayer.headshot_url}
                    name={selectedPlayer.nombre}
                    fallback={selectedPlayer.jersey || initials(selectedPlayer.nombre)}
                    className="sp-prof-img"
                  />
                </div>
                <div className="sp-prof-id">
                  <div className="sp-prof-club">
                    <Avatar src={selectedPlayer.team_logo} name={selectedPlayer.team_name} fallback={initials(selectedPlayer.team_name)} className="sp-prof-logo" />
                    <span>{selectedPlayer.team_name}</span>
                  </div>
                  <h3>{selectedPlayer.nombre}</h3>
                  <div className="sp-prof-tags">
                    {stMeta && <span className={`sp-prof-badge ${stMeta.cls}`}>{stMeta.label}</span>}
                    <span>{selectedPlayer.posicion}</span>
                    {selectedPlayer.jersey && <span>#{selectedPlayer.jersey}</span>}
                  </div>
                  {selectedPlayer.motivo_baja && (
                    <p className="sp-prof-injury">{selectedPlayer.motivo_baja}</p>
                  )}
                </div>
              </div>

              <div className="sp-prof-section">
                <span className="sp-prof-sec-title">Resumen de temporada</span>
                <div className="sp-prof-kpis">
                  <div><small>Partidos</small><strong>{selectedPlayer.stats.appearances}</strong></div>
                  <div><small>Titularidades</small><strong>{selectedPlayer.stats.starts}</strong></div>
                  <div><small>Minutos</small><strong>{selectedPlayer.stats.minutes}</strong></div>
                  <div><small>Goles</small><strong>{selectedPlayer.stats.goals}</strong></div>
                  <div><small>Asistencias</small><strong>{selectedPlayer.stats.assists}</strong></div>
                  <div><small>Tiros</small><strong>{selectedPlayer.stats.shots}</strong></div>
                  <div><small>A puerta</small><strong>{selectedPlayer.stats.shots_on_target}</strong></div>
                  <div><small>Faltas</small><strong>{selectedPlayer.stats.fouls_committed}</strong></div>
                  <div><small>Amarillas / Rojas</small><strong>{selectedPlayer.stats.yellow_cards} / {selectedPlayer.stats.red_cards}</strong></div>
                </div>
              </div>

              <div className="sp-prof-section">
                <span className="sp-prof-sec-title">Producción por 90 minutos</span>
                <div className="sp-prof-p90">
                  <div><span>xG / 90</span><b>{selectedPlayer.stats.xg_per_90.toFixed(2)}</b></div>
                  <div><span>xA / 90</span><b>{selectedPlayer.stats.xa_per_90.toFixed(2)}</b></div>
                  <div><span>Tiros / 90</span><b>{selectedPlayer.stats.shots_per_90.toFixed(2)}</b></div>
                  <div><span>A puerta / 90</span><b>{selectedPlayer.stats.sot_per_90.toFixed(2)}</b></div>
                  <div><span>Faltas / 90</span><b>{selectedPlayer.stats.fouls_per_90.toFixed(2)}</b></div>
                  <div><span>Amarillas / 90</span><b>{selectedPlayer.stats.yellow_per_90.toFixed(2)}</b></div>
                </div>
              </div>

              <div className="sp-prof-foot">
                <span>Fuente: {selectedPlayer.stats.source}</span>
                {selectedPlayer.minutos_esperados != null && (
                  <span>Min. est.: {selectedPlayer.minutos_esperados}'</span>
                )}
              </div>
            </>
          ) : (
            <p>Selecciona un jugador para ver su perfil.</p>
          )}
        </aside>
      </div>

      {/* Bottom: Full Directory to browse ALL players from both clubs */}
      <div className="sp-card sp-dir-card">
        <div className="sp-dir-head">
          <div>
            <h3>Todos los jugadores</h3>
            <p>{directoryPlayers.length} jugadores mostrados de {allPlayers.length} totales entre ambos equipos</p>
          </div>
          <div className="sp-dir-controls">
            <div className="sp-lu-toggle">
              {([['ambos', 'Ambos'], ['barca', 'Barça'], ['rival', 'Rival']] as const).map(([v, label]) => (
                <button key={v} type="button" className={dirTeam === v ? 'active' : ''} onClick={() => setDirTeam(v)}>
                  {label}
                </button>
              ))}
            </div>
            <div className="sp-lu-toggle">
              {([['todos', 'Todos'], ['titular', 'Titulares'], ['suplente', 'Suplentes'], ['baja', 'Bajas']] as const).map(([v, label]) => (
                <button key={v} type="button" className={dirStatus === v ? 'active' : ''} onClick={() => setDirStatus(v)}>
                  {label}
                </button>
              ))}
            </div>
            <input
              type="search"
              className="sp-dir-search"
              placeholder="Buscar jugador, dorsal o posición…"
              value={dirQuery}
              onChange={e => setDirQuery(e.target.value)}
            />
          </div>
        </div>

        <div className="sp-dir-grid">
          {directoryPlayers.map(p => {
            const isSel = selectedPlayer && playerKey(p) === playerKey(selectedPlayer)
            const sm = statusMeta(p.estado)
            return (
              <button
                key={playerKey(p)}
                type="button"
                className={`sp-dir-item ${isSel ? 'selected' : ''}`}
                onClick={() => selectAndFocus(p)}
              >
                <Avatar src={p.headshot_url} name={p.nombre} fallback={p.jersey || initials(p.nombre)} className="sp-dir-av" />
                <div className="sp-dir-meta">
                  <strong>{p.nombre}</strong>
                  <small>{p.team_name} · {p.posicion}{p.jersey ? ` · #${p.jersey}` : ''}</small>
                </div>
                <span className={`sp-prof-badge ${sm.cls}`}>{sm.label}</span>
              </button>
            )
          })}
        </div>
      </div>
    </section>
  )
}
