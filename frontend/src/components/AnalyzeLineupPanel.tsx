import { useEffect, useMemo, useRef, useState } from 'react'
import {
  parsePlayerAnalysis,
  requestApi,
  type AnalyzeLineupData,
  type LineupProfilePlayer,
  type LineupProfileTeam,
  type PlayerAnalysisData,
  type PlayerMatchLog,
  type Simulation,
} from '../api'
import type { SavedPick } from './ScoutAnalyzePanel'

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

type PlayerMarketDef = {
  key: keyof Pick<
    PlayerMatchLog,
    | 'shots'
    | 'shots_on_target'
    | 'goals'
    | 'assists'
    | 'goal_or_assist'
    | 'fouls_committed'
    | 'fouls_suffered'
    | 'yellow_cards'
    | 'offsides'
    | 'saves'
    | 'goals_conceded'
    | 'clean_sheet'
  >
  label: string
  defaultLine: number
  lines: number[]
  isBinary?: boolean
  simKey?: string
}

const OUTFIELD_MARKETS: PlayerMarketDef[] = [
  { key: 'shots', label: 'Tiros', defaultLine: 1.5, lines: [0.5, 1.5, 2.5, 3.5], simKey: '+1.5 Tiros' },
  { key: 'shots_on_target', label: 'Tiros a puerta', defaultLine: 0.5, lines: [0.5, 1.5, 2.5], simKey: '+0.5 Tiros Puerta' },
  { key: 'goals', label: 'Goles', defaultLine: 0.5, lines: [0.5, 1.5], simKey: '+0.5 Gol' },
  { key: 'assists', label: 'Asistencias', defaultLine: 0.5, lines: [0.5, 1.5], simKey: '+0.5 Asistencia' },
  { key: 'goal_or_assist', label: 'Gol o Asistencia', defaultLine: 0.5, lines: [0.5], simKey: 'Gol o Asistencia' },
  { key: 'fouls_committed', label: 'Faltas cometidas', defaultLine: 0.5, lines: [0.5, 1.5, 2.5], simKey: '+0.5 Faltas' },
  { key: 'fouls_suffered', label: 'Faltas recibidas', defaultLine: 0.5, lines: [0.5, 1.5, 2.5] },
  { key: 'yellow_cards', label: 'Tarjetas', defaultLine: 0.5, lines: [0.5], simKey: '+0.5 Tarjeta' },
  { key: 'offsides', label: 'Fueras de juego', defaultLine: 0.5, lines: [0.5, 1.5] },
]

const GK_MARKETS: PlayerMarketDef[] = [
  { key: 'saves', label: 'Paradas', defaultLine: 2.5, lines: [1.5, 2.5, 3.5, 4.5], simKey: '+2.5 Paradas' },
  { key: 'goals_conceded', label: 'Goles encajados', defaultLine: 0.5, lines: [0.5, 1.5, 2.5] },
  { key: 'clean_sheet', label: 'Portería a cero', defaultLine: 0.5, lines: [0.5], isBinary: true, simKey: 'Portería a cero' },
  { key: 'yellow_cards', label: 'Tarjetas', defaultLine: 0.5, lines: [0.5], simKey: '+0.5 Tarjeta' },
]

function findPlayerMcProp(simData: Simulation | null, p: LineupProfilePlayer, marketDef: PlayerMarketDef, line: number, direction: 'over' | 'under') {
  if (!simData || direction !== 'over') return null
  const team = p.team_id === simData.barca.id ? simData.barca : simData.rival
  const allP = [...team.titulares, ...team.suplentes]
  const lowName = p.nombre.toLowerCase()
  const simP = allP.find(x => x.id === p.id || x.nombre.toLowerCase() === lowName)
  if (!simP) return null
  let key = marketDef.simKey
  if (marketDef.key === 'shots_on_target' && line === 1.5) key = '+1.5 Tiros Puerta'
  if (marketDef.key === 'goals' && line === 1.5) key = '+1.5 Goles'
  if (marketDef.key === 'saves') key = `+${line} Paradas`
  if (!key) return null
  return simP.mercados[key] || null
}

export function AnalyzeLineupPanel({
  data,
  loading,
  error,
  onRetry,
  apiBase = '',
  competitionSlug = 'esp.1',
  simData = null,
  onSavePick,
}: {
  data: AnalyzeLineupData | null
  loading: boolean
  error: string
  onRetry: () => void
  apiBase?: string
  competitionSlug?: string
  simData?: Simulation | null
  onSavePick?: (pick: SavedPick) => void
}) {
  const [pitchView, setPitchView] = useState<'ambos' | 'barca' | 'rival'>('ambos')
  const [selectedKey, setSelectedKey] = useState<string>('')
  const [dirTeam, setDirTeam] = useState<'ambos' | 'barca' | 'rival'>('ambos')
  const [dirStatus, setDirStatus] = useState<'todos' | 'titular' | 'suplente' | 'baja'>('todos')
  const [dirQuery, setDirQuery] = useState('')

  // Individual Player Match-by-Match Analyzer state
  const [analysis, setAnalysis] = useState<PlayerAnalysisData | null>(null)
  const [analysisLoading, setAnalysisLoading] = useState(false)
  const [analysisError, setAnalysisError] = useState('')
  const analysisCacheRef = useRef<Record<string, PlayerAnalysisData>>({})
  const [pMarketKey, setPMarketKey] = useState<string>('shots')
  const [pLine, setPLine] = useState<number>(1.5)
  const [pDir, setPDir] = useState<'over' | 'under'>('over')
  const [pSample, setPSample] = useState<5 | 10 | 15>(10)
  const [pOnlyStarters, setPOnlyStarters] = useState<boolean>(false)
  const [pVenue, setPVenue] = useState<'all' | 'home' | 'away'>('all')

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

  const isGk = selectedPlayer?.posicion === 'GK'
  const marketList = isGk ? GK_MARKETS : OUTFIELD_MARKETS

  // Reset market when toggling between GK and outfield player
  useEffect(() => {
    if (!marketList.some(m => m.key === pMarketKey)) {
      setPMarketKey(marketList[0].key)
      setPLine(marketList[0].defaultLine)
      setPDir('over')
    }
  }, [isGk, marketList, pMarketKey])

  // Lazy-fetch real ESPN match-by-match logs for the active player
  useEffect(() => {
    if (!selectedPlayer) return
    const pKey = `${selectedPlayer.team_id}::${selectedPlayer.id}::${selectedPlayer.nombre}::${competitionSlug}`
    const cached = analysisCacheRef.current[pKey]
    if (cached) {
      setAnalysis(cached)
      setAnalysisError('')
      setAnalysisLoading(false)
      return
    }
    let cancelled = false
    setAnalysisLoading(true)
    setAnalysisError('')
    const qs = new URLSearchParams({
      team_id: selectedPlayer.team_id,
      player_name: selectedPlayer.nombre,
      athlete_id: selectedPlayer.id,
      competition_slug: competitionSlug || 'esp.1',
    })
    requestApi(apiBase, `/api/player-analysis?${qs.toString()}`)
      .then(parsePlayerAnalysis)
      .then(res => {
        if (cancelled) return
        analysisCacheRef.current[pKey] = res
        setAnalysis(res)
      })
      .catch(e => {
        if (!cancelled) {
          setAnalysis(null)
          setAnalysisError(e instanceof Error ? e.message : 'No se pudieron cargar los partidos del jugador.')
        }
      })
      .finally(() => { if (!cancelled) setAnalysisLoading(false) })
    return () => { cancelled = true }
  }, [selectedPlayer, apiBase, competitionSlug])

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

  const activeMarket = marketList.find(m => m.key === pMarketKey) || marketList[0]
  const filteredLogs = useMemo(() => {
    const raw = analysis?.logs || []
    return raw
      .filter(l => (!pOnlyStarters || l.starter))
      .filter(l => (pVenue === 'all' ? true : pVenue === 'home' ? l.is_home : !l.is_home))
      .slice(-pSample)
  }, [analysis, pOnlyStarters, pVenue, pSample])

  const evaluatedLogs = useMemo(() => {
    return filteredLogs.map(log => {
      const val = Number(log[activeMarket.key] ?? 0)
      const hit = activeMarket.isBinary
        ? (pDir === 'over' ? val >= 1 : val === 0)
        : (pDir === 'over' ? val > pLine : val < pLine)
      return { log, val, hit }
    })
  }, [filteredLogs, activeMarket, pLine, pDir])

  const totalLogs = evaluatedLogs.length
  const hitLogs = evaluatedLogs.filter(x => x.hit).length
  const hitPct = totalLogs > 0 ? Math.round((hitLogs / totalLogs) * 100) : 0
  const avgVal = totalLogs > 0 ? evaluatedLogs.reduce((acc, x) => acc + x.val, 0) / totalLogs : 0
  const maxBar = useMemo(() => {
    if (activeMarket.isBinary) return 1
    const mx = evaluatedLogs.reduce((acc, x) => Math.max(acc, x.val), 0)
    return Math.max(mx + 1, Math.ceil(pLine) + 1, 2)
  }, [evaluatedLogs, pLine, activeMarket.isBinary])
  const lineBottomPct = activeMarket.isBinary ? 50 : Math.min(95, Math.max(5, (pLine / maxBar) * 100))
  const mcProp = selectedPlayer ? findPlayerMcProp(simData, selectedPlayer, activeMarket, pLine, pDir) : null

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
  const selLabel = selectedPlayer
    ? activeMarket.isBinary
      ? `${selectedPlayer.short_name} · ${activeMarket.label} (${pDir === 'over' ? 'Sí' : 'No'})`
      : `${selectedPlayer.short_name} · ${pDir === 'over' ? 'Más de' : 'Menos de'} ${pLine} ${activeMarket.label.toLowerCase()}`
    : ''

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
                {data.alineacion_fuente ? ` · ${data.alineacion_fuente}` : ''} · Pulsa un jugador para analizarlo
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

        {/* Right: Active Player Profile + Individual Match-by-Match Analyzer */}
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

              {/* Match-by-Match Individual Analyzer */}
              <div className="sp-prof-section sp-pa-box">
                <div className="sp-pa-head">
                  <span className="sp-prof-sec-title">Analizar jugador · Partido a partido</span>
                  {mcProp && mcProp.probabilidad != null && (
                    <span className="sp-pa-mc">
                      MC {mcProp.probabilidad.toFixed(0)}%{mcProp.cuota != null ? ` (@${mcProp.cuota.toFixed(2)})` : ''}
                    </span>
                  )}
                </div>

                <div className="sp-market-pills sp-pa-markets">
                  {marketList.map(m => (
                    <button
                      key={m.key}
                      type="button"
                      className={pMarketKey === m.key ? 'active' : ''}
                      onClick={() => {
                        setPMarketKey(m.key)
                        setPLine(m.defaultLine)
                        setPDir('over')
                      }}
                    >
                      {m.label}
                    </button>
                  ))}
                </div>

                <div className="sp-pa-controls">
                  {activeMarket.isBinary ? (
                    <div className="sp-lu-toggle">
                      <button type="button" className={pDir === 'over' ? 'active' : ''} onClick={() => setPDir('over')}>Sí</button>
                      <button type="button" className={pDir === 'under' ? 'active' : ''} onClick={() => setPDir('under')}>No</button>
                    </div>
                  ) : (
                    <>
                      <select className="sp-pa-select" value={pDir} onChange={e => setPDir(e.target.value as 'over' | 'under')}>
                        <option value="over">Más de</option>
                        <option value="under">Menos de</option>
                      </select>
                      <div className="sp-lu-toggle">
                        {activeMarket.lines.map(lv => (
                          <button key={lv} type="button" className={pLine === lv ? 'active' : ''} onClick={() => setPLine(lv)}>
                            {lv}
                          </button>
                        ))}
                      </div>
                    </>
                  )}
                </div>

                <div className="sp-pa-subfilters">
                  <div className="sp-lu-toggle">
                    {([5, 10, 15] as const).map(n => (
                      <button key={n} type="button" className={pSample === n ? 'active' : ''} onClick={() => setPSample(n)}>
                        L{n}
                      </button>
                    ))}
                  </div>
                  <select className="sp-pa-select" value={pVenue} onChange={e => setPVenue(e.target.value as 'all' | 'home' | 'away')}>
                    <option value="all">Todos</option>
                    <option value="home">Local</option>
                    <option value="away">Visitante</option>
                  </select>
                  <button
                    type="button"
                    className={`sp-pa-chip ${pOnlyStarters ? 'active' : ''}`}
                    onClick={() => setPOnlyStarters(s => !s)}
                  >
                    Solo titular
                  </button>
                </div>

                {analysisLoading ? (
                  <div className="sp-pa-empty">Cargando partidos reales de {selectedPlayer.short_name}…</div>
                ) : analysisError ? (
                  <div className="sp-pa-empty">{analysisError}</div>
                ) : !totalLogs ? (
                  <div className="sp-pa-empty">Sin partidos registrados con este filtro.</div>
                ) : (
                  <>
                    <div className="sp-pa-stats-strip">
                      <span>Acierto <b className={hitPct >= 70 ? 'txt-green' : hitPct >= 45 ? 'txt-amber' : 'txt-red'}>{hitPct}%</b> ({hitLogs}/{totalLogs})</span>
                      {!activeMarket.isBinary && <span>Media <b>{avgVal.toFixed(2)}</b></span>}
                    </div>

                    <div className="sp-pa-chart">
                      {!activeMarket.isBinary && (
                        <div className="sp-pa-threshold" style={{ bottom: `calc(40px + ${(lineBottomPct / 100) * 120}px)` }} />
                      )}
                      <div className="sp-pa-bars" style={{ gridTemplateColumns: `repeat(${totalLogs}, minmax(16px, 1fr))` }}>
                        {evaluatedLogs.map(({ log, val, hit }, i) => {
                          const hPct = activeMarket.isBinary ? (hit ? 82 : 34) : Math.min(100, Math.max(8, (val / maxBar) * 100))
                          return (
                            <div
                              key={`${log.event_id}-${i}`}
                              className="sp-pa-col"
                              title={`${log.date} · ${log.is_home ? 'vs' : '@'} ${log.opponent} (${log.score})${log.starter ? ' · Titular' : ' · Suplente'} · ${activeMarket.label}: ${val}`}
                            >
                              <div className="sp-pa-track">
                                <span className="sp-pa-val">{activeMarket.isBinary ? (hit ? 'S' : 'N') : val}</span>
                                <div className={`sp-pa-bar ${hit ? 'hit' : 'miss'}`} style={{ height: `${hPct}%` }} />
                              </div>
                              <div className="sp-pa-axis">
                                <span className={`sp-pa-ha ${log.is_home ? 'home' : 'away'}`}>{log.is_home ? 'L' : 'V'}</span>
                                <small>{log.date}</small>
                              </div>
                            </div>
                          )
                        })}
                      </div>
                    </div>

                    {onSavePick && (
                      <button
                        type="button"
                        className="sp-save-pick-btn sp-pa-save"
                        onClick={() => onSavePick({
                          id: `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
                          matchTitle: `${data.barca.nombre} vs ${data.rival.nombre}`,
                          marketKey: activeMarket.key,
                          marketLabel: activeMarket.label,
                          selectionLabel: selLabel,
                          direction: pDir,
                          line: pLine,
                          hitRatePct: hitPct,
                          hits: hitLogs,
                          total: totalLogs,
                          mcProb: mcProp?.probabilidad ?? null,
                          mcOdds: mcProp?.cuota ?? null,
                          status: 'pending',
                          createdAt: new Date().toLocaleTimeString('es-ES', { hour: '2-digit', minute: '2-digit' }),
                        })}
                      >
                        Guardar pick de {selectedPlayer.short_name}
                      </button>
                    )}
                  </>
                )}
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
                  <span>Min. est.: {selectedPlayer.minutos_esperados}&apos;</span>
                )}
              </div>
            </>
          ) : (
            <p>Selecciona un jugador para ver su perfil.</p>
          )}
        </aside>
      </div>

      {/* Bottom: Full Directory to browse & analyze ALL players from both clubs */}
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
