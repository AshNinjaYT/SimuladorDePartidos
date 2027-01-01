import { useEffect, useRef, useState } from 'react'
import { parseAnalyzeLineup, parseLiveOdds, parseMeta, parsePlayedMatchStats, parseSchedule, parseScoutAnalysis, parseSimulation, requestApi, type AnalyzeLineupData, type LineupStatus, type LiveOddsData, type Meta, type Metric, type PlayedMatchStats, type Player, type ScheduleData, type ScheduleMatch, type ScoutAnalysisData, type Simulation, type Team } from './api'
import { AnalyzeLineupPanel } from './components/AnalyzeLineupPanel'
import { RefereeModal } from './components/RefereeModal'
import { ScoutAnalyzePanel, type SavedPick } from './components/ScoutAnalyzePanel'
import { ScoutDuelPanel, ScoutStandingsPanel } from './components/ScoutDuelStandings'

function formatOddsAge(iso: string) {
  if (!iso) return ''
  try {
    const mins = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 60000))
    if (mins < 1) return 'Act. ahora'
    if (mins < 60) return `Act. hace ${mins} min`
    const hrs = Math.floor(mins / 60)
    return `Act. hace ${hrs} h`
  } catch { return '' }
}
function formatMadridDate(iso: string) {
  if (!iso) return '—'
  try {
    const d = new Date(iso)
    const day = new Intl.DateTimeFormat('es-ES', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'Europe/Madrid' }).format(d)
    const time = new Intl.DateTimeFormat('es-ES', { hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Madrid' }).format(d)
    return `${day} · ${time}`
  } catch { return iso }
}

type IconName = 'refresh' | 'play' | 'close' | 'search' | 'info' | 'arrow' | 'connect' | 'pitch' | 'check'
function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  const paths = {
    refresh: <><path d="M20 7v5h-5M4 17v-5h5" /><path d="M6 7a7 7 0 0 1 12-1l2 3M4 15l2 3a7 7 0 0 0 12-1" /></>,
    play: <path d="m9 5 10 7-10 7Z" />,
    close: <path d="m6 6 12 12M6 18 18 6" />,
    search: <><circle cx="10" cy="10" r="6" /><path d="m15 15 5 5" /></>,
    info: <><circle cx="12" cy="12" r="9" /><path d="M12 11v6m0-10v.1" /></>,
    arrow: <path d="M4 12h16m-5-5 5 5-5 5" />,
    connect: <><path d="m8 3 1 4m6-5 1 4M6 8l12-3 1 5-4 5 1 5M7 8l1 5 6 2" /></>,
    pitch: <><path d="M4 3h16v18H4zM4 12h16M8 3v4h8V3m-8 18v-4h8v4" /><circle cx="12" cy="12" r="3" /></>,
    check: <path d="m5 12 4 4L19 6" />,
  }
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>
}
const fmt = (v: number | null | undefined, digits = 1) => v == null ? '—' : v.toFixed(digits)
const initials = (name: string) => name.split(/\s+/).filter(Boolean).map(n => n[0]).join('').slice(0, 3).toUpperCase()
const playerKey = (team: Team, player: Player) => `${team.id}:${player.id}`
const markets = ['+0.5 Gol', '+1.5 Goles', '+0.5 Asistencia', 'Gol o Asistencia', '+0.5 Tiros Puerta', '+1.5 Tiros Puerta', '+1.5 Tiros', '+0.5 Faltas', '+0.5 Tarjeta']
const gkMarkets = ['Portería a cero', '+1.5 Paradas', '+2.5 Paradas', '+3.5 Paradas', '+4.5 Paradas', '+0.5 Tarjeta']
const simTabs = ['Goles y Partido', 'Córners', 'Tiros y Tarjetas', 'Faltas', 'Jugadores', 'Marcadores Exactos', 'Backtest']
const analyzeTabs = ['Gráficas y Picks', 'Alineación', 'Duelo', 'Clasificación', 'Partido jugado'] as const
type AnalyzeTab = typeof analyzeTabs[number]
type Workspace = 'simular' | 'analizar' | 'picks'
const SAVED_PICKS_KEY = 'barcapredict-saved-picks-v1'
function readSavedPicks(): SavedPick[] {
  try {
    const raw = localStorage.getItem(SAVED_PICKS_KEY)
    const parsed = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed) ? parsed : []
  } catch { return [] }
}
type Member = { team: Team; player: Player; starter: boolean }

function compShortLabel(slug: string) {
  if (slug === 'esp.1') return 'LALIGA'
  if (slug === 'uefa.champions') return 'UCL'
  if (slug === 'esp.copa_del_rey') return 'COPA'
  if (slug === 'esp.super_cup') return 'SUPERCOPA'
  return 'TORNEO'
}
function SafeImage({ src, name, fallback, className = '', apiBase = '' }: { src?: string | null; name: string; fallback: string; className?: string; apiBase?: string }) {
  const [stage, setStage] = useState<'direct' | 'proxy' | 'failed'>('direct')
  useEffect(() => setStage('direct'), [src])
  const validSrc = src && src.startsWith('http') ? src : ''
  if (!validSrc || stage === 'failed') {
    return <span className={`image ${className}`}><span aria-label={name}>{fallback}</span></span>
  }
  const activeUrl = stage === 'direct'
    ? validSrc
    : `${apiBase.replace(/\/+$/, '')}/api/image-proxy?url=${encodeURIComponent(validSrc)}`
  return (
    <span className={`image ${className}`}>
      <img
        src={activeUrl}
        alt={name}
        referrerPolicy="no-referrer"
        onError={() => setStage(s => (s === 'direct' ? 'proxy' : 'failed'))}
      />
    </span>
  )
}
function Logo({ team }: { team?: { nombre: string; logo_url: string } }) {
  return <SafeImage src={team?.logo_url} name={team ? `Escudo de ${team.nombre}` : 'Equipo pendiente'} fallback={team ? initials(team.nombre) : '—'} className="club-logo" />
}
function Portrait({ player, className = '' }: { player: Player; className?: string }) {
  return <SafeImage src={player.headshot_url} name={player.nombre} fallback={player.jersey || initials(player.nombre) || '—'} className={`portrait ${className}`} />
}
function Status({ state, starter = false, source = null }: { state?: LineupStatus; starter?: boolean; source?: string | null }) {
  const srcSuffix = !starter && source ? ` · ${source}` : ''
  return <span className={`lineup-status ${state || 'unknown'}`}><i />{state === 'confirmada' ? (starter ? 'Titular confirmado' : `Alineación confirmada${srcSuffix}`) : state === 'probable' ? (starter ? 'Titular probable' : `Alineación probable${srcSuffix}`) : 'Alineación sin confirmar'}</span>
}
function Ring({ value }: { value: number | null | undefined }) {
  const color = value == null ? '#262626' : value >= 70 ? '#22C55E' : value >= 45 ? '#F59E0B' : '#EF4444'
  const circumference = 2 * Math.PI * 43
  return <div className="gauge" role="img" aria-label={value == null ? 'Probabilidad no disponible' : `${fmt(value)} por ciento`}>
    <svg viewBox="0 0 100 100" aria-hidden="true">
      <circle cx="50" cy="50" r="43" stroke="#262626" fill="none" strokeWidth="7" />
      <circle cx="50" cy="50" r="43" stroke={color} fill="none" strokeWidth="7" strokeLinecap="round" strokeDasharray={`${circumference * (value ?? 0) / 100} ${circumference}`} transform="rotate(-90 50 50)" opacity={value == null || value === 0 ? 0 : 1} />
    </svg>
    <span>{fmt(value)}{value != null && <small>%</small>}</span>
  </div>
}
function lookupBookieOdd(oddsMap: Record<string, number> | undefined, titulo: string): number | null {
  if (!oddsMap || !titulo) return null
  if (oddsMap[titulo] != null) return oddsMap[titulo]
  const low = titulo.toLowerCase()
  for (const [k, v] of Object.entries(oddsMap)) {
    if (k.toLowerCase() === low) return v
  }
  return null
}
function MetricView({ metric, title, mini = false, liveOdds = null, onPickOdd, children }: { metric?: Metric; title?: string; mini?: boolean; liveOdds?: LiveOddsData | null; onPickOdd?: (odd: number, prob: number | null | undefined, bookie: string) => void; children?: React.ReactNode }) {
  const mTitle = metric?.titulo || title || ''
  const wOdd = !mini ? lookupBookieOdd(liveOdds?.winamax.odds, mTitle) : null
  const pOdd = !mini ? lookupBookieOdd(liveOdds?.pokerstars.odds, mTitle) : null
  const wTip = wOdd != null ? `Winamax: @${wOdd.toFixed(2)} (clic para enviar a Calculadora EV)` : liveOdds?.winamax.reason || 'Requiere ODDS_API_KEY'
  const pTip = pOdd != null ? `PokerStars: @${pOdd.toFixed(2)} (clic para enviar a Calculadora EV)` : liveOdds?.pokerstars.reason || 'No disponible en The Odds API'
  return (
    <article className={mini ? 'mini-metric' : 'metric-card card'}>
      {children}
      <h3>{title || metric?.titulo}</h3>
      <Ring value={metric?.probabilidad} />
      <p>Cuota @{fmt(metric?.cuota, 2)}{!mini && <> <b>·</b> Media {fmt(metric?.media, 2)}</>}</p>
      {!mini && (
        <div className="bookie-odds-row">
          <button
            type="button"
            className={`bookie-chip ${wOdd != null ? 'is-live' : 'is-off'}`}
            disabled={wOdd == null}
            title={wTip}
            onClick={() => wOdd != null && onPickOdd?.(wOdd, metric?.probabilidad, 'Winamax')}
          >
            <span>Winamax</span>
            <b>{wOdd != null ? `@${wOdd.toFixed(2)}` : '@—'}</b>
          </button>
          <button
            type="button"
            className={`bookie-chip ${pOdd != null ? 'is-live' : 'is-off'}`}
            disabled={pOdd == null}
            title={pTip}
            onClick={() => pOdd != null && onPickOdd?.(pOdd, metric?.probabilidad, 'PokerStars')}
          >
            <span>PokerStars</span>
            <b>{pOdd != null ? `@${pOdd.toFixed(2)}` : '@—'}</b>
          </button>
        </div>
      )}
    </article>
  )
}
function Empty({ title, text, icon = 'info' }: { title: string; text?: string; icon?: IconName }) {
  return <div className="empty-state"><Icon name={icon} size={23} /><strong>{title}</strong>{text && <p>{text}</p>}</div>
}
const Y_HOME_4 = [6, 18.5, 31.5, 44]
const Y_HOME_5 = [5.5, 15.5, 25.5, 35.5, 45]
const Y_AWAY_4 = [94, 81.5, 68.5, 56]
const Y_AWAY_5 = [94.5, 84.5, 74.5, 64.5, 55]
const X_SLOTS: Record<number, number[]> = {
  1: [50],
  2: [32, 68],
  3: [18, 50, 82],
  4: [13, 37.5, 62.5, 87],
}

function positions(team: Team, isAway: boolean, both: boolean) {
  const hasTactical = team.titulares.some(p => p.line_index != null && p.slot_ratio != null)
  if (hasTactical) {
    const uniqueLines = Array.from(new Set(team.titulares.map(p => p.line_index ?? 0))).sort((a, b) => a - b)
    const numLines = uniqueLines.length
    const byLine = new Map<number, Player[]>()
    for (const p of team.titulares) {
      const li = p.line_index ?? 0
      const arr = byLine.get(li) || []
      arr.push(p)
      byLine.set(li, arr)
    }
    for (const arr of byLine.values()) {
      arr.sort((a, b) => (a.slot_ratio ?? 0.5) - (b.slot_ratio ?? 0.5))
    }

    return team.titulares.map(player => {
      const li = player.line_index ?? 0
      const linePos = Math.max(0, uniqueLines.indexOf(li))
      const peers = byLine.get(li) || [player]
      const colIdx = Math.max(0, peers.indexOf(player))
      const count = peers.length
      const preset = X_SLOTS[count]
      const baseX = preset ? preset[colIdx] : (count <= 1 ? 50 : 13 + (colIdx * 74) / (count - 1))
      const x = (both && !isAway) ? 100 - baseX : baseX

      let y: number
      if (!both) {
        y = numLines <= 1 ? 50 : 10 + (linePos / (numLines - 1)) * 78
      } else if (isAway) {
        if (numLines === 4) y = Y_AWAY_4[linePos]
        else if (numLines === 5) y = Y_AWAY_5[linePos]
        else y = numLines <= 1 ? 94 : 94.5 - (linePos / (numLines - 1)) * 39.5
      } else {
        if (numLines === 4) y = Y_HOME_4[linePos]
        else if (numLines === 5) y = Y_HOME_5[linePos]
        else y = numLines <= 1 ? 6 : 5.5 + (linePos / (numLines - 1)) * 39.5
      }
      return { player, x, y }
    })
  }

  const formation = team.formacion.split('-').map(Number)
  const valid = formation.length >= 2 && formation.every(n => Number.isInteger(n) && n > 0) && formation.reduce((a, b) => a + b, 0) === 10
  const rows = valid ? [1, ...formation] : null
  return team.titulares.map((player, index) => {
    if (rows) {
      let preceding = 0
      for (let row = 0; row < rows.length; row++) {
        if (index < preceding + rows[row]) {
          const count = rows[row]
          const colIdx = index - preceding
          const preset = X_SLOTS[count]
          const baseX = preset ? preset[colIdx] : (count === 1 ? 50 : 13 + (colIdx * 74) / (count - 1))
          const x = (both && !isAway) ? 100 - baseX : baseX
          const numLines = rows.length
          let y: number
          if (!both) y = 10 + (row / (numLines - 1)) * 78
          else if (isAway) y = numLines === 4 ? Y_AWAY_4[row] : numLines === 5 ? Y_AWAY_5[row] : 94.5 - (row / (numLines - 1)) * 39.5
          else y = numLines === 4 ? Y_HOME_4[row] : numLines === 5 ? Y_HOME_5[row] : 5.5 + (row / (numLines - 1)) * 39.5
          return { player, x, y }
        }
        preceding += rows[row]
      }
    }
    const row = Math.floor(index / 4), count = Math.min(4, team.titulares.length - row * 4)
    const baseX = count === 1 ? 50 : 13 + ((index % 4) * 74) / (count - 1)
    const x = (both && !isAway) ? 100 - baseX : baseX
    const y = both ? (isAway ? 94 - row * 12 : 6 + row * 12) : 10 + row * 24
    return { player, x, y }
  })
}
const BAJA_PRIORITY: Record<string, number> = { sancionado: 0, lesionado: 1, duda: 2, disponible: 3 }
type AltaManual = { teamId: string; teamName: string; id: string; nombre: string; motivo?: string; estado?: string }
type XiOverride = { out: string; in: string }
type SavedMatchEntry = {
  data: Simulation
  manual: Member[]
  altas: AltaManual[]
  barcaOverrides: XiOverride[]
  rivalOverrides: XiOverride[]
  savedAt: number
}
const SIM_CACHE_KEY = 'barcapredict-sim-cache-v1'
function matchCacheKey(rivalId: string, isLocal: boolean, eventId: string | null) {
  return eventId ? `ev:${eventId}` : `${rivalId}:${isLocal ? 'local' : 'visitante'}`
}
function readSimCache(): Record<string, SavedMatchEntry> {
  try {
    const raw = localStorage.getItem(SIM_CACHE_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {}
  } catch { return {} }
}
function writeSimCache(cache: Record<string, SavedMatchEntry>) {
  try {
    const entries = Object.entries(cache).sort((a, b) => (b[1]?.savedAt || 0) - (a[1]?.savedAt || 0)).slice(0, 10)
    localStorage.setItem(SIM_CACHE_KEY, JSON.stringify(Object.fromEntries(entries)))
  } catch { /* ignore storage quota errors */ }
}

export default function App() {
  const [base, setBase] = useState(() => { try { return localStorage.getItem('predict-api') || '' } catch { return '' } })
  const [baseDraft, setBaseDraft] = useState(base)
  const [connectionOpen, setConnectionOpen] = useState(false)
  const [meta, setMeta] = useState<Meta | null>(null)
  const [schedule, setSchedule] = useState<ScheduleData | null>(null)
  const [schedTab, setSchedTab] = useState<'all' | 'upcoming' | 'played'>('all')
  const [schedComp, setSchedComp] = useState<string>('all')
  const [schedOrder, setSchedOrder] = useState<'chrono' | 'comp'>('chrono')
  const [schedDrawerOpen, setSchedDrawerOpen] = useState(false)
  const nextMatchRowRef = useRef<HTMLButtonElement | null>(null)
  const [activeEventId, setActiveEventId] = useState<string | null>(null)
  const [activeCompSlug, setActiveCompSlug] = useState<string>('esp.1')
  const [customMatch, setCustomMatch] = useState(false)
  const [data, setData] = useState<Simulation | null>(null)
  const [opponent, setOpponent] = useState('')
  const [venue, setVenue] = useState('local')
  const [refModalOpen, setRefModalOpen] = useState(false)
  const [iterations, setIterations] = useState('100000')
  const [loading, setLoading] = useState(false)
  const [connecting, setConnecting] = useState(true)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState('')
  const [manual, setManual] = useState<Member[]>([])
  const [altas, setAltas] = useState<AltaManual[]>([])
  const [barcaOverrides, setBarcaOverrides] = useState<XiOverride[]>([])
  const [rivalOverrides, setRivalOverrides] = useState<XiOverride[]>([])
  const [swapOpen, setSwapOpen] = useState(false)
  const [benchPromoteId, setBenchPromoteId] = useState<string | null>(null)
  const [refreshingLineup, setRefreshingLineup] = useState(false)
  const [hasUnappliedChanges, setHasUnappliedChanges] = useState(false)
  const [search, setSearch] = useState('')
  const overridesRef = useRef({
    manual: [] as Member[],
    altas: [] as AltaManual[],
    barcaOverrides: [] as XiOverride[],
    rivalOverrides: [] as XiOverride[],
  })
  overridesRef.current = { manual, altas, barcaOverrides, rivalOverrides }
  const [pitchFilter, setPitchFilter] = useState('Ambos XI')
  const [bench, setBench] = useState('barca')
  const [workspace, setWorkspace] = useState<Workspace>('simular')
  const [analyzeTab, setAnalyzeTab] = useState<AnalyzeTab>('Gráficas y Picks')
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [scoutData, setScoutData] = useState<ScoutAnalysisData | null>(null)
  const [scoutLoading, setScoutLoading] = useState(false)
  const [analyzeLineup, setAnalyzeLineup] = useState<AnalyzeLineupData | null>(null)
  const [analyzeLineupLoading, setAnalyzeLineupLoading] = useState(false)
  const [analyzeLineupError, setAnalyzeLineupError] = useState('')
  const [analyzeLineupReload, setAnalyzeLineupReload] = useState(0)
  const lineupCacheRef = useRef<Record<string, AnalyzeLineupData>>({})
  const [savedPicks, setSavedPicks] = useState<SavedPick[]>(readSavedPicks)
  const [tab, setTab] = useState(simTabs[0])
  const [playersFilter, setPlayersFilter] = useState('Ambos')
  const [market, setMarket] = useState(markets[0])
  const [toast, setToast] = useState('')
  const [odds, setOdds] = useState('')
  const [evProbability, setEvProbability] = useState('')
  const [liveOdds, setLiveOdds] = useState<LiveOddsData | null>(null)
  const [liveOddsLoading, setLiveOddsLoading] = useState(false)
  const [liveOddsTick, setLiveOddsTick] = useState(0)
  const forceOddsRefreshRef = useRef(false)
  const [playedEventId, setPlayedEventId] = useState<string>('')
  const [playedCompSlug, setPlayedCompSlug] = useState<string>('esp.1')
  const [playedStats, setPlayedStats] = useState<PlayedMatchStats | null>(null)
  const [playedLoading, setPlayedLoading] = useState(false)
  const [playedError, setPlayedError] = useState('')
  const generation = useRef(0)
  const connectGeneration = useRef(0)
  const simCacheRef = useRef<Record<string, SavedMatchEntry>>(readSimCache())
  const [reload, setReload] = useState(0)
  useEffect(() => {
    const current = ++connectGeneration.current
    setConnecting(true); setError(''); setMeta(null)
    Promise.all([
      requestApi(base, '/api/meta').then(parseMeta),
      requestApi(base, '/api/schedule').then(parseSchedule).catch(() => null),
    ]).then(([metaRes, schedRes]) => {
      if (current !== connectGeneration.current) return
      setMeta(metaRes)
      setSchedule(schedRes)
      const next = schedRes?.next_match
      const latestPlayed = [...(schedRes?.played || [])].sort((a, b) => b.date_iso.localeCompare(a.date_iso))[0]
      if (latestPlayed) {
        setPlayedEventId(old => old || latestPlayed.event_id)
        setPlayedCompSlug(old => old || latestPlayed.competition_slug)
      }
      if (next) {
        setCustomMatch(false)
        setOpponent(next.rival_name)
        setVenue(next.barca_es_local ? 'local' : 'visitante')
        setActiveEventId(next.event_id)
        setActiveCompSlug(next.competition_slug)
        restoreMatchOrClear(next.rival_name, next.barca_es_local, next.event_id)
      } else {
        setCustomMatch(true)
        setOpponent(old => metaRes.equipos.some(t => t.id === old && t.id !== metaRes.barca_id) ? old : metaRes.equipos.find(t => t.id !== metaRes.barca_id)?.id || '')
      }
    }).catch(e => { if (current === connectGeneration.current) setError(e instanceof Error ? e.message : 'No se pudo conectar con la API.') })
      .finally(() => { if (current === connectGeneration.current) setConnecting(false) })
    return () => { connectGeneration.current++ }
  }, [base, reload])
  useEffect(() => { if (toast) { const timeout = setTimeout(() => setToast(''), 2500); return () => clearTimeout(timeout) } }, [toast])
  useEffect(() => {
    if (workspace !== 'analizar' || analyzeTab !== 'Partido jugado' || !playedEventId) return
    let cancelled = false
    setPlayedLoading(true)
    setPlayedError('')
    requestApi(base, `/api/match-stats?event_id=${encodeURIComponent(playedEventId)}&competition_slug=${encodeURIComponent(playedCompSlug || 'esp.1')}`)
      .then(parsePlayedMatchStats)
      .then(res => { if (!cancelled) setPlayedStats(res) })
      .catch(e => { if (!cancelled) setPlayedError(e instanceof Error ? e.message : 'No se pudieron cargar las estadísticas del partido.') })
      .finally(() => { if (!cancelled) setPlayedLoading(false) })
    return () => { cancelled = true }
  }, [workspace, analyzeTab, playedEventId, playedCompSlug, base])
  const activeMatchDate = (schedule?.upcoming.find(m => m.event_id === activeEventId) || schedule?.played.find(m => m.event_id === activeEventId) || schedule?.next_match)?.date_iso || ''
  useEffect(() => {
    if (!meta || !opponent) return
    let cancelled = false
    setLiveOddsLoading(true)
    const shouldForce = forceOddsRefreshRef.current
    forceOddsRefreshRef.current = false
    const qs = new URLSearchParams({
      rival_id: opponent,
      barca_local: String(venue === 'local'),
      competition_slug: activeCompSlug || 'esp.1',
    })
    if (activeMatchDate) qs.set('match_date', activeMatchDate)
    if (shouldForce) qs.set('forzar_actualizacion', 'true')
    requestApi(base, `/api/odds?${qs.toString()}`)
      .then(parseLiveOdds)
      .then(res => { if (!cancelled) setLiveOdds(res) })
      .catch(() => { if (!cancelled) setLiveOdds(null) })
      .finally(() => { if (!cancelled) setLiveOddsLoading(false) })
    return () => { cancelled = true }
  }, [base, meta, opponent, venue, activeCompSlug, activeMatchDate, liveOddsTick])
  useEffect(() => {
    if (!meta || !opponent) return
    let cancelled = false
    setScoutLoading(true)
    requestApi(base, `/api/scout-analysis?rival_id=${encodeURIComponent(opponent)}&barca_local=${venue === 'local'}`)
      .then(parseScoutAnalysis)
      .then(res => { if (!cancelled) setScoutData(res) })
      .catch(() => { if (!cancelled) setScoutData(null) })
      .finally(() => { if (!cancelled) setScoutLoading(false) })
    return () => { cancelled = true }
  }, [base, meta, opponent, venue])
  useEffect(() => {
    if (workspace !== 'analizar' || !meta || !opponent) return
    const key = `${opponent}::${venue}::${activeEventId || 'custom'}::${activeCompSlug}`
    const cached = lineupCacheRef.current[key]
    if (cached && analyzeLineupReload === 0) {
      setAnalyzeLineup(cached)
      setAnalyzeLineupError('')
      return
    }
    let cancelled = false
    setAnalyzeLineupLoading(true)
    setAnalyzeLineupError('')
    const qs = new URLSearchParams({
      rival_id: opponent,
      barca_local: String(venue === 'local'),
      competition_slug: activeCompSlug || 'esp.1',
    })
    if (activeEventId) qs.set('event_id', activeEventId)
    requestApi(base, `/api/lineup?${qs.toString()}`)
      .then(parseAnalyzeLineup)
      .then(res => {
        if (cancelled) return
        lineupCacheRef.current[key] = res
        setAnalyzeLineup(res)
      })
      .catch(e => {
        if (!cancelled) setAnalyzeLineupError(e instanceof Error ? e.message : 'No se pudo cargar la alineación.')
      })
      .finally(() => { if (!cancelled) setAnalyzeLineupLoading(false) })
    return () => { cancelled = true }
  }, [workspace, meta, opponent, venue, activeEventId, activeCompSlug, base, analyzeLineupReload])
  useEffect(() => {
    if (schedDrawerOpen && nextMatchRowRef.current) {
      const id = setTimeout(() => {
        nextMatchRowRef.current?.scrollIntoView({ block: 'center', behavior: 'smooth' })
      }, 40)
      return () => clearTimeout(id)
    }
  }, [schedDrawerOpen, schedTab, schedComp, schedOrder])
  const members: Member[] = data ? [data.barca, data.rival].flatMap(team => [...team.titulares.map(player => ({ team, player, starter: true })), ...team.suplentes.map(player => ({ team, player, starter: false }))]) : []
  const allSearchableMembers: Member[] = data ? [data.barca, data.rival].flatMap(team => {
    const starterIds = new Set(team.titulares.map(p => p.id))
    return team.plantilla.map(player => ({ team, player, starter: starterIds.has(player.id) }))
  }) : []
  const detail = members.find(m => playerKey(m.team, m.player) === selected) || allSearchableMembers.find(m => playerKey(m.team, m.player) === selected)
  const home = data ? data.barca_local ? data.barca : data.rival : undefined
  const away = data ? data.barca_local ? data.rival : data.barca : undefined
  const autoBajas = data ? [data.barca, data.rival].flatMap(team => team.bajas.filter(b => !altas.some(a => a.teamId === team.id && a.nombre === b.nombre)).map(b => ({ ...b, team }))) : []
  const unavailable = (member: Member) => autoBajas.some(b => b.team.id === member.team.id && b.id === member.player.id) || manual.some(m => playerKey(m.team, m.player) === playerKey(member.team, member.player))
  const addManual = (member: Member) => {
    if (loading) return
    if (!manual.some(m => playerKey(m.team, m.player) === playerKey(member.team, member.player)) && !autoBajas.some(b => b.team.id === member.team.id && b.id === member.player.id)) {
      const next = [...overridesRef.current.manual, member]
      overridesRef.current.manual = next
      setManual(next)
      setHasUnappliedChanges(true)
    }
    setSearch('')
  }
  const removeManual = (member: Member) => {
    if (loading) return
    const next = overridesRef.current.manual.filter(b => playerKey(b.team, b.player) !== playerKey(member.team, member.player))
    overridesRef.current.manual = next
    setManual(next)
    setHasUnappliedChanges(true)
  }
  const toggleBajaRow = (team: Team, b: { id: string; nombre: string; motivo?: string; estado?: string }) => {
    if (loading) return
    const isRecovered = overridesRef.current.altas.some(a => a.teamId === team.id && a.nombre === b.nombre)
    if (isRecovered) {
      const next = overridesRef.current.altas.filter(a => !(a.teamId === team.id && a.nombre === b.nombre))
      overridesRef.current.altas = next
      setAltas(next)
    } else {
      const next = [...overridesRef.current.altas, { teamId: team.id, teamName: team.nombre, id: b.id, nombre: b.nombre, motivo: b.motivo, estado: b.estado }]
      overridesRef.current.altas = next
      setAltas(next)
    }
    setHasUnappliedChanges(true)
  }
  const toggleDetailAvailability = (member: Member) => {
    if (loading) return
    const isMan = overridesRef.current.manual.some(m => playerKey(m.team, m.player) === playerKey(member.team, member.player))
    if (isMan) {
      removeManual(member)
      return
    }
    const autoItem = member.team.bajas.find(b => b.nombre === member.player.nombre || b.id === member.player.id)
    if (autoItem) {
      toggleBajaRow(member.team, autoItem)
      return
    }
    const isRec = overridesRef.current.altas.some(a => a.teamId === member.team.id && a.nombre === member.player.nombre)
    if (isRec) {
      const next = overridesRef.current.altas.filter(a => !(a.teamId === member.team.id && a.nombre === member.player.nombre))
      overridesRef.current.altas = next
      setAltas(next)
      setHasUnappliedChanges(true)
      return
    }
    addManual(member)
  }
  const applyLocalSwap = (team: Team, outPlayer: Player, inPlayer: Player) => {
    if (!data || outPlayer.nombre === inPlayer.nombre) return
    const isBarca = team.id === data.barca.id
    const op: XiOverride = { out: outPlayer.nombre, in: inPlayer.nombre }
    if (isBarca) {
      const next = [...overridesRef.current.barcaOverrides, op]
      overridesRef.current.barcaOverrides = next
      setBarcaOverrides(next)
    } else {
      const next = [...overridesRef.current.rivalOverrides, op]
      overridesRef.current.rivalOverrides = next
      setRivalOverrides(next)
    }
    setHasUnappliedChanges(true)

    const patchTeam = (t: Team): Team => {
      const outIdx = t.titulares.findIndex(p => p.nombre === outPlayer.nombre)
      if (outIdx < 0) return t
      const inStarterIdx = t.titulares.findIndex(p => p.nombre === inPlayer.nombre)
      const nextTitulares = [...t.titulares]
      let nextSuplentes = [...t.suplentes]
      if (inStarterIdx >= 0) {
        const a = nextTitulares[outIdx], b = nextTitulares[inStarterIdx]
        nextTitulares[outIdx] = { ...b, formation_place: a.formation_place, tactical_role: a.tactical_role, line_index: a.line_index, slot_ratio: a.slot_ratio }
        nextTitulares[inStarterIdx] = { ...a, formation_place: b.formation_place, tactical_role: b.tactical_role, line_index: b.line_index, slot_ratio: b.slot_ratio }
      } else {
        const a = nextTitulares[outIdx]
        nextTitulares[outIdx] = { ...inPlayer, formation_place: a.formation_place, tactical_role: a.tactical_role, line_index: a.line_index, slot_ratio: a.slot_ratio, minutos: a.line_index === 0 ? 90 : 78 }
        nextSuplentes = [{ ...a, minutos: 22 }, ...nextSuplentes.filter(s => s.nombre !== inPlayer.nombre)]
      }
      return { ...t, titulares: nextTitulares, suplentes: nextSuplentes }
    }
    setData({ ...data, barca: isBarca ? patchTeam(data.barca) : data.barca, rival: !isBarca ? patchTeam(data.rival) : data.rival })
    setSelected(playerKey(team, inPlayer))
    setSwapOpen(false)
    setBenchPromoteId(null)
  }
  const hasPendingChanges = manual.length > 0 || altas.length > 0 || barcaOverrides.length > 0 || rivalOverrides.length > 0
  const changeSettings = () => {
    generation.current++
    overridesRef.current = { manual: [], altas: [], barcaOverrides: [], rivalOverrides: [] }
    setData(null); setSelected(''); setManual([]); setAltas([]); setBarcaOverrides([]); setRivalOverrides([]); setHasUnappliedChanges(false); setSwapOpen(false); setBenchPromoteId(null); setError('')
  }
  const restoreMatchOrClear = (rivalId: string, isLocal: boolean, eventId: string | null): boolean => {
    const key = matchCacheKey(rivalId, isLocal, eventId)
    const saved = simCacheRef.current[key]
    if (!saved || !saved.data) {
      changeSettings()
      return false
    }
    generation.current++
    const restoredManual = Array.isArray(saved.manual) ? saved.manual : []
    const restoredAltas = Array.isArray(saved.altas) ? saved.altas : []
    const restoredBarca = Array.isArray(saved.barcaOverrides) ? saved.barcaOverrides : []
    const restoredRival = Array.isArray(saved.rivalOverrides) ? saved.rivalOverrides : []
    overridesRef.current = {
      manual: restoredManual,
      altas: restoredAltas,
      barcaOverrides: restoredBarca,
      rivalOverrides: restoredRival,
    }
    setManual(restoredManual)
    setAltas(restoredAltas)
    setBarcaOverrides(restoredBarca)
    setRivalOverrides(restoredRival)
    setData(saved.data)
    setHasUnappliedChanges(false)
    setSwapOpen(false)
    setBenchPromoteId(null)
    setError('')
    setSelected(saved.data.barca.titulares[0] ? playerKey(saved.data.barca, saved.data.barca.titulares[0]) : '')
    return true
  }
  async function simulateMatch(opts?: { rivalId?: string; isLocal?: boolean; eventId?: string | null; compSlug?: string; metaObj?: Meta; forceRefresh?: boolean; clearOverrides?: boolean }) {
    const m = opts?.metaObj || meta
    const rId = opts?.rivalId ?? opponent
    if (!m || !rId || loading) return
    const current = ++generation.current
    const resetManual = Boolean(opts?.clearOverrides)
    if (resetManual) {
      overridesRef.current = { manual: [], altas: [], barcaOverrides: [], rivalOverrides: [] }
      setManual([])
      setAltas([])
      setBarcaOverrides([])
      setRivalOverrides([])
      setHasUnappliedChanges(false)
      setSwapOpen(false)
      setBenchPromoteId(null)
    }
    const activeOverrides = overridesRef.current
    const targetIsLocal = opts?.isLocal ?? (venue === 'local')
    const targetEventId = opts?.eventId !== undefined ? opts.eventId : activeEventId
    setLoading(true); setError('')
    try {
      const result = parseSimulation(await requestApi(base, '/api/simulate', {
        rival_id: rId,
        barca_local: targetIsLocal,
        simulaciones: Number(iterations),
        bajas_manuales: resetManual ? [] : activeOverrides.manual.map(x => ({ equipo_id: x.team.id, jugador_id: x.player.id })),
        altas_manuales: resetManual ? [] : activeOverrides.altas.map(a => ({ equipo_id: a.teamId, jugador_id: a.nombre })),
        barca_xi_override: resetManual ? [] : activeOverrides.barcaOverrides,
        rival_xi_override: resetManual ? [] : activeOverrides.rivalOverrides,
        event_id: targetEventId,
        competition_slug: opts?.compSlug ?? activeCompSlug,
        forzar_actualizacion: opts?.forceRefresh ?? false,
      }))
      if (current !== generation.current) return
      setData(result)
      setHasUnappliedChanges(false)
      setSelected(old => [result.barca, result.rival].some(t => [...t.titulares, ...t.suplentes].some(p => playerKey(t, p) === old)) ? old : result.barca.titulares[0] ? playerKey(result.barca, result.barca.titulares[0]) : '')
      const cacheKey = matchCacheKey(rId, targetIsLocal, targetEventId)
      const nextCache: Record<string, SavedMatchEntry> = {
        ...simCacheRef.current,
        [cacheKey]: {
          data: result,
          manual: resetManual ? [] : activeOverrides.manual,
          altas: resetManual ? [] : activeOverrides.altas,
          barcaOverrides: resetManual ? [] : activeOverrides.barcaOverrides,
          rivalOverrides: resetManual ? [] : activeOverrides.rivalOverrides,
          savedAt: Date.now(),
        },
      }
      simCacheRef.current = nextCache
      writeSimCache(nextCache)
      setToast(resetManual ? 'Alineación sincronizada desde internet.' : 'Simulación recibida. Datos actualizados.')
    } catch (e) { if (current === generation.current) setError(e instanceof Error ? e.message : 'No se pudo completar la simulación.') }
    finally { setLoading(false); setRefreshingLineup(false) }
  }
  const simulate = () => simulateMatch()
  const refreshLineupFromInternet = () => {
    if (!meta || !opponent || loading) return
    setRefreshingLineup(true)
    simulateMatch({ forceRefresh: true, clearOverrides: true })
  }
  const selectScheduleMatch = (m: ScheduleMatch) => {
    setSchedDrawerOpen(false)
    setCustomMatch(false)
    setOpponent(m.rival_name)
    setVenue(m.barca_es_local ? 'local' : 'visitante')
    setActiveEventId(m.event_id)
    setActiveCompSlug(m.competition_slug)
    if (m.status === 'played') {
      setPlayedEventId(m.event_id)
      setPlayedCompSlug(m.competition_slug)
    }
    const restored = restoreMatchOrClear(m.rival_name, m.barca_es_local, m.event_id)
    setToast(restored
      ? `Última simulación guardada restaurada (${m.home_team} vs ${m.away_team}). Pulsa Simular para recalcular.`
      : `Partido seleccionado: ${m.home_team} vs ${m.away_team}. Pulsa Simular cuando estés listo.`)
  }
  const openCustomMatch = () => {
    setCustomMatch(true)
    setActiveEventId(null)
    setActiveCompSlug('esp.1')
    const fallbackOpp = opponent || meta?.equipos.find(t => t.id !== meta.barca_id)?.id || ''
    if (fallbackOpp && fallbackOpp !== opponent) setOpponent(fallbackOpp)
    if (fallbackOpp) restoreMatchOrClear(fallbackOpp, venue === 'local', null)
  }
  const exitCustomMatch = () => {
    const next = schedule?.next_match
    if (next) {
      selectScheduleMatch(next)
    } else {
      setCustomMatch(false)
    }
  }
  const searchResults = search ? allSearchableMembers.filter(m => m.player.nombre.toLocaleLowerCase('es').includes(search.toLocaleLowerCase('es')) && !manual.some(b => playerKey(b.team, b.player) === playerKey(m.team, m.player)) && !unavailable(m)) : []
  const benchTeam = data ? bench === 'barca' ? data.barca : data.rival : undefined
  const teamList = data ? pitchFilter === 'Solo Barça' ? [data.barca] : pitchFilter === 'Solo Rival' ? [data.rival] : [home!, away!] : []
  const marketPlayers = members.filter(m => playersFilter === 'Ambos' || (playersFilter === 'FC Barcelona' ? m.team.id === data?.barca.id : m.team.id === data?.rival.id))
  const stats = tab === 'Backtest' ? data?.backtest : data?.estadisticas[tab]
  const ev = odds !== '' && evProbability !== '' && Number(odds) >= 1 && Number(evProbability) >= 0 && Number(evProbability) <= 100 ? Number(odds) * Number(evProbability) - 100 : null
  const addSavedPick = (pick: SavedPick) => {
    const next = [{ ...pick, status: pick.status || 'pending' }, ...savedPicks].slice(0, 40)
    setSavedPicks(next)
    try { localStorage.setItem(SAVED_PICKS_KEY, JSON.stringify(next)) } catch { /* ignore */ }
    setToast(`Pick guardado: ${pick.selectionLabel || `${pick.marketLabel} (${pick.direction === 'over' ? 'Más de' : 'Menos de'} ${pick.line})`}`)
  }
  const updateSavedPickStatus = (id: string, status: 'pending' | 'won' | 'lost') => {
    const next = savedPicks.map(p => (p.id === id ? { ...p, status } : p))
    setSavedPicks(next)
    try { localStorage.setItem(SAVED_PICKS_KEY, JSON.stringify(next)) } catch { /* ignore */ }
  }
  const removeSavedPick = (id: string) => {
    const next = savedPicks.filter(p => p.id !== id)
    setSavedPicks(next)
    try { localStorage.setItem(SAVED_PICKS_KEY, JSON.stringify(next)) } catch { /* ignore */ }
  }

  const metaRivalObj = meta?.equipos.find(t => t.id === opponent)
  const displayHome = home || (venue === 'local'
    ? { nombre: 'FC Barcelona', logo_url: meta?.equipos.find(t => t.id === meta.barca_id)?.logo_url || '', formacion: '' }
    : { nombre: opponent || 'Equipo local', logo_url: metaRivalObj?.logo_url || scoutData?.home_logo || '', formacion: '' })
  const displayAway = away || (venue === 'local'
    ? { nombre: opponent || 'Equipo visitante', logo_url: metaRivalObj?.logo_url || scoutData?.away_logo || '', formacion: '' }
    : { nombre: 'FC Barcelona', logo_url: meta?.equipos.find(t => t.id === meta.barca_id)?.logo_url || '', formacion: '' })
  const activeScheduleObj = schedule?.upcoming.find(m => m.event_id === activeEventId) || schedule?.played.find(m => m.event_id === activeEventId) || schedule?.next_match

  return <div className={`sp-shell ${sidebarCollapsed ? 'collapsed' : ''}`}>
    {mobileMenuOpen && <div className="sp-mobile-overlay" onClick={() => setMobileMenuOpen(false)} />}
    <aside className={`sp-sidebar ${mobileMenuOpen ? 'open' : ''}`}>
      <div className="sp-sb-brand">
        <a href="#" className="brand"><span className="brand-symbol"><i /><i /><i /><i /></span>{!sidebarCollapsed && <>barça<span>predict</span></>}</a>
      </div>
      <nav className="sp-sb-nav" aria-label="Menú principal">
        {([
          ['simular', 'Simular'],
          ['analizar', 'Analizar'],
        ] as [Workspace, string][]).map(([ws, lbl]) => (
          <button
            key={ws}
            type="button"
            className={`sp-sb-item ${workspace === ws ? 'active' : ''}`}
            onClick={() => { setWorkspace(ws); setMobileMenuOpen(false) }}
            title={lbl}
          >
            <span className="sp-sb-dot" />
            {!sidebarCollapsed && <span>{lbl}</span>}
            {!sidebarCollapsed && ws === 'simular' && hasPendingChanges && <em className="sp-sb-count">XI</em>}
          </button>
        ))}
        <div className="sp-sb-divider" />
        <button
          type="button"
          className={`sp-sb-item ${workspace === 'picks' ? 'active' : ''}`}
          onClick={() => { setWorkspace('picks'); setMobileMenuOpen(false) }}
          title="Mis picks y EV"
        >
          <span className="sp-sb-dot" />
          {!sidebarCollapsed && <><span>Mis picks</span>{savedPicks.length > 0 && <em className="sp-sb-count">{savedPicks.length}</em>}</>}
        </button>
        <button
          type="button"
          className="sp-sb-item"
          onClick={() => { setSchedDrawerOpen(true); setMobileMenuOpen(false) }}
          title="Calendario completo"
        >
          <span className="sp-sb-dot" />
          {!sidebarCollapsed && <span>Calendario</span>}
        </button>
      </nav>
      <button type="button" className="sp-sb-collapse" onClick={() => setSidebarCollapsed(c => !c)}>
        {sidebarCollapsed ? '>>' : 'Contraer menú'}
      </button>
    </aside>

    <div className="sp-content-wrap">
      <header className="sp-topbar">
        <button type="button" className="sp-burger" onClick={() => setMobileMenuOpen(o => !o)} aria-label="Abrir menú">
          <i /><i /><i />
        </button>
        <div className="sp-topbar-info">
          <span className="sp-tb-pill"><i className={meta ? 'green' : 'amber'} />{connecting ? 'Conectando API…' : meta ? 'API conectada' : 'API sin conexión'}</span>
          {(data?.compute_backend || meta?.compute_backend) && (
            <span className="sp-tb-pill muted">{data?.compute_backend || meta?.compute_backend}</span>
          )}
        </div>
        <div className="sp-topbar-actions">
          <button type="button" className="button secondary sp-tb-btn" onClick={() => setSchedDrawerOpen(true)}>Calendario</button>
          <button type="button" className="button secondary sp-tb-btn" onClick={() => setConnectionOpen(!connectionOpen)}><Icon name="connect" size={14} />Conexión</button>
        </div>
      </header>
      <main>
      {connectionOpen && <form className="connection-panel card" onSubmit={e => {
        e.preventDefault()
        const trimmed = baseDraft.trim().replace(/\/+$/, '')
        if (trimmed && !/^https?:\/\/[^/]+/i.test(trimmed)) { setError('Introduce una dirección HTTP o HTTPS válida.'); return }
        generation.current++; setData(null); setManual([]); setSelected('')
        try { localStorage.setItem('predict-api', trimmed) } catch { /* Storage may be unavailable in private contexts. */ }
        setBase(trimmed); setReload(r => r + 1)
      }}><div><h2>Conexión con el servidor</h2><p>Déjalo vacío para usar la API del mismo dominio. Un servidor externo debe permitir CORS.</p></div><label>URL del backend<input type="url" placeholder="https://tu-servidor" value={baseDraft} onChange={e => setBaseDraft(e.target.value)} /></label><button className="button primary" type="submit" disabled={connecting}>Conectar<Icon name="arrow" /></button></form>}
      {error && <div className="connection-alert" role="alert"><Icon name="info" /><div><strong>No se han podido cargar los datos</strong><p>{error} No se mostrarán resultados sin una respuesta válida del servidor.</p></div><button onClick={() => setConnectionOpen(true)}>Revisar conexión<Icon name="arrow" size={14} /></button></div>}
      {/* Tira compacta superior de 1 fila + boton Calendario completo */}
      <section className="schedule-strip-wrap">
        <div className="schedule-strip">
          {(() => {
            const recentPlayed = (schedule?.played || []).slice(0, 2).reverse()
            const nextThree = (schedule?.upcoming || []).slice(0, 3)
            const stripMatches = [...recentPlayed, ...nextThree]
            if (!stripMatches.length) {
              return <span className="strip-empty">Cargando calendario oficial del FC Barcelona…</span>
            }
            return stripMatches.map(m => {
              const isActive = activeEventId === m.event_id
              const isNext = schedule?.next_match?.event_id === m.event_id
              return (
                <button key={m.event_id} type="button" className={`strip-card ${isNext ? 'is-next' : ''} ${isActive ? 'active' : ''}`} onClick={() => selectScheduleMatch(m)}>
                  <div className="strip-card-top">
                    <span className="comp-pill">{compShortLabel(m.competition_slug)}</span>
                    <span className="strip-date">{formatMadridDate(m.date_iso)}</span>
                  </div>
                  <div className="strip-card-teams">
                    <span className="strip-team">
                      <SafeImage src={m.home_logo} name={m.home_team} fallback={initials(m.home_team)} className="strip-logo" apiBase={base} />
                      <span>{m.home_team}</span>
                    </span>
                    <strong className="strip-score">
                      {m.status === 'played' && m.home_score != null && m.away_score != null ? `${m.home_score}-${m.away_score}` : 'vs'}
                    </strong>
                    <span className="strip-team away">
                      <span>{m.away_team}</span>
                      <SafeImage src={m.away_logo} name={m.away_team} fallback={initials(m.away_team)} className="strip-logo" apiBase={base} />
                    </span>
                  </div>
                </button>
              )
            })
          })()}
        </div>
        <button type="button" className="button secondary strip-open-btn" onClick={() => setSchedDrawerOpen(true)}>
          Calendario completo
        </button>
      </section>

      {schedDrawerOpen && (
        <div className="schedule-drawer-backdrop" role="dialog" aria-modal="true" aria-label="Calendario Oficial FC Barcelona" onClick={() => setSchedDrawerOpen(false)}>
          <div className="schedule-drawer" onClick={e => e.stopPropagation()}>
            <div className="drawer-header">
              <div>
                <h2>Calendario Oficial FC Barcelona</h2>
                <p>Temporada 2026-27 · LaLiga, Champions League, Copa y Supercopa</p>
              </div>
              <button type="button" className="drawer-close" aria-label="Cerrar calendario" onClick={() => setSchedDrawerOpen(false)}>
                <Icon name="close" size={16} />
              </button>
            </div>
            <div className="drawer-controls">
              <div className="segmented">
                <button type="button" className={schedTab === 'all' ? 'active' : ''} onClick={() => setSchedTab('all')}>
                  Todos ({(schedule?.played.length ?? 0) + (schedule?.upcoming.length ?? 0)})
                </button>
                <button type="button" className={schedTab === 'upcoming' ? 'active' : ''} onClick={() => setSchedTab('upcoming')}>
                  Próximos ({schedule?.upcoming.length ?? 0})
                </button>
                <button type="button" className={schedTab === 'played' ? 'active' : ''} onClick={() => setSchedTab('played')}>
                  Disputados ({schedule?.played.length ?? 0})
                </button>
              </div>
              <div className="segmented">
                <button type="button" className={schedOrder === 'chrono' ? 'active' : ''} onClick={() => setSchedOrder('chrono')}>Cronológico</button>
                <button type="button" className={schedOrder === 'comp' ? 'active' : ''} onClick={() => setSchedOrder('comp')}>Por Competición</button>
              </div>
            </div>
            <div className="comp-pills">
              <button type="button" className={schedComp === 'all' ? 'active' : ''} onClick={() => setSchedComp('all')}>Todas</button>
              {(schedule?.competitions || []).map(c => (
                <button key={c.slug} type="button" className={schedComp === c.slug ? 'active' : ''} onClick={() => setSchedComp(c.slug)}>
                  <span className="comp-pill">{compShortLabel(c.slug)}</span>
                  {c.name}
                </button>
              ))}
            </div>
            <div className="drawer-list">
              {(() => {
                const allChrono = [...(schedule?.played || []), ...(schedule?.upcoming || [])].sort((a, b) => a.date_iso.localeCompare(b.date_iso))
                const rawList = schedTab === 'all'
                  ? allChrono
                  : schedTab === 'upcoming'
                    ? (schedule?.upcoming || [])
                    : (schedule?.played || [])
                const filtered = schedComp === 'all' ? rawList : rawList.filter(m => m.competition_slug === schedComp)
                if (!filtered.length) return <div className="schedule-empty">No hay partidos registrados para este filtro.</div>

                const renderRow = (m: ScheduleMatch) => {
                  const isActive = activeEventId === m.event_id
                  const isNext = schedule?.next_match?.event_id === m.event_id
                  const resLabel = m.barca_result === 'W' ? 'V' : m.barca_result === 'D' ? 'E' : m.barca_result === 'L' ? 'D' : ''
                  return (
                    <button key={m.event_id} ref={isNext ? nextMatchRowRef : undefined} type="button" className={`schedule-row ${isNext ? 'is-next' : ''} ${isActive ? 'active' : ''}`} onClick={() => selectScheduleMatch(m)}>
                      <div className="sched-meta">
                        <span className="sched-date">{formatMadridDate(m.date_iso)}</span>
                        <span className="sched-comp">
                          <span className="comp-pill">{compShortLabel(m.competition_slug)}</span>
                          {m.round_label}
                        </span>
                      </div>
                      <div className="sched-teams">
                        <span className="sched-team home">
                          <span>{m.home_team}</span>
                          <SafeImage src={m.home_logo} name={m.home_team} fallback={initials(m.home_team)} className="sched-logo" apiBase={base} />
                        </span>
                        <span className="sched-center">
                          {m.status === 'played' && m.home_score != null && m.away_score != null ? (
                            <>
                              <strong>{m.home_score} – {m.away_score}</strong>
                              {resLabel && <em className={`res-pill ${m.barca_result}`}>{resLabel}</em>}
                            </>
                          ) : (
                            <span className="sched-vs">vs</span>
                          )}
                        </span>
                        <span className="sched-team away">
                          <SafeImage src={m.away_logo} name={m.away_team} fallback={initials(m.away_team)} className="sched-logo" apiBase={base} />
                          <span>{m.away_team}</span>
                        </span>
                      </div>
                      <div className="sched-badge-col">
                        {isNext && <span className="next-tag">Siguiente partido</span>}
                      </div>
                    </button>
                  )
                }

                if (schedOrder === 'comp' && schedComp === 'all') {
                  return (schedule?.competitions || []).map(c => {
                    const group = filtered.filter(m => m.competition_slug === c.slug)
                    if (!group.length) return null
                    return (
                      <div key={c.slug} className="sched-comp-group">
                        <div className="sched-comp-header">
                          <span className="comp-pill">{compShortLabel(c.slug)}</span>
                          <span>{c.name}</span>
                          <small>{group.length} partidos</small>
                        </div>
                        {group.map(renderRow)}
                      </div>
                    )
                  })
                }
                return filtered.map(renderRow)
              })()}
            </div>
          </div>
        </div>
      )}

      <section className="top-section">
        {workspace === 'simular' && (
          <>
            <div className="controls card">
              {customMatch && (
                <>
                  <label className="rival-control"><span>Rival <small>(LaLiga)</small></span><div className="select-with-logo"><Logo team={meta?.equipos.find(t => t.id === opponent)} /><select disabled={!meta || loading} value={opponent} onChange={e => { const nextOpp = e.target.value; setActiveEventId(null); setActiveCompSlug('esp.1'); setOpponent(nextOpp); restoreMatchOrClear(nextOpp, venue === 'local', null) }}><option value="" disabled>{connecting ? 'Cargando equipos…' : 'Selecciona un rival'}</option>{meta?.equipos.filter(t => t.id !== meta.barca_id).map(t => <option key={t.id} value={t.id}>{t.nombre}</option>)}</select></div></label>
                  <div className="venue-control"><span className="control-label">Condición del Barça</span><div className="segmented">{['local', 'visitante'].map(v => <button key={v} disabled={loading} className={venue === v ? 'active' : ''} onClick={() => { setActiveEventId(null); setVenue(v); restoreMatchOrClear(opponent, v === 'local', null) }}>{v === 'local' ? 'Local' : 'Visitante'}</button>)}</div></div>
                </>
              )}
              <label className="simulation-control"><span>Simulaciones</span><select disabled={loading} value={iterations} onChange={e => setIterations(e.target.value)}>{[[100000, '100k'], [250000, '250k'], [500000, '500k'], [1000000, '1M'], ...(meta?.gpu_available ? [[2000000, '2M']] : [])].map(([v, label]) => <option key={v} value={v}>{label}</option>)}</select></label>
              <div className="control-actions">
                <button type="button" className="button secondary" disabled={loading || connecting} onClick={customMatch ? exitCustomMatch : openCustomMatch}>{customMatch ? 'Volver al partido' : 'Partido personalizado'}</button>
                <button type="button" className="button secondary" disabled={loading || connecting} onClick={() => { simulateMatch({ forceRefresh: true }) }}><Icon name="refresh" />Actualizar</button>
                <button type="button" className="button primary" disabled={!meta || !opponent || loading} onClick={simulate}><Icon name="play" size={14} />{loading ? 'Simulando…' : 'Simular'}</button>
              </div>
            </div>
            <div className="scoreboard sp-match-header card" aria-busy={loading}>
              <div className="match-context">
                <span>{(data?.competition_name || activeScheduleObj?.competition_name || 'LALIGA').toUpperCase()}</span>
                <span>·</span>
                <span>{activeScheduleObj?.round_label || (data?.match_status === 'played' ? 'OUT-OF-SAMPLE' : 'ANÁLISIS DEL PARTIDO')}</span>
                {activeScheduleObj?.date_iso && <><span>·</span><span>{formatMadridDate(activeScheduleObj.date_iso)}</span></>}
                {activeScheduleObj?.venue && <><span>·</span><span>{activeScheduleObj.venue}</span></>}
              </div>
              <div className="score-main"><div className="team"><Logo team={displayHome} /><div><h2>{displayHome.nombre}</h2><p>Local <b>·</b> {displayHome.formacion || 'Esperando XI'}</p></div></div><div className="score"><span>{data ? 'xG SIMULADO' : 'LISTO PARA SIMULAR'}</span><strong>{data ? <>{fmt(data.xg.local, 2)}<i>–</i>{fmt(data.xg.visitante, 2)}</> : <>—<i>vs</i>—</>}</strong><small>{data ? 'Goles esperados (Monte Carlo)' : 'Pulsa Simular para calcular cuotas'}</small>{data?.match_status === 'played' && data.real_home_score != null && data.real_away_score != null && <div className="real-score-badge">Resultado final real: <strong>{data.real_home_score} – {data.real_away_score}</strong></div>}</div><div className="team away"><div><h2>{displayAway.nombre}</h2><p>Visitante <b>·</b> {displayAway.formacion || 'Esperando XI'}</p></div><Logo team={displayAway} /></div></div>
              <div className="distribution-labels"><span><b>1</b> Local <strong>{fmt(data?.probabilidades.local)}{data?.probabilidades.local != null && '%'}</strong></span><span><b>X</b> Empate <strong>{fmt(data?.probabilidades.empate)}{data?.probabilidades.empate != null && '%'}</strong></span><span><b>2</b> Visitante <strong>{fmt(data?.probabilidades.visitante)}{data?.probabilidades.visitante != null && '%'}</strong></span></div>
              <div className="distribution-track">{data && [data.probabilidades.local, data.probabilidades.empate, data.probabilidades.visitante].map((value, i) => <span key={i} style={{ width: `${value ?? 0}%` }} />)}</div>
              <div className="score-footer"><div className="status-chips"><Status state={data?.alineacion_estado} source={data?.alineacion_fuente} /><button type="button" className={`ref-chip-btn ${data?.arbitro_estado === 'confirmado' ? 'confirmed' : ''}`} disabled={!data?.arbitro} onClick={() => setRefModalOpen(true)}><i />{data?.arbitro_estado === 'confirmado' && data.arbitro ? `Árbitro: ${data.arbitro.nombre} · ${data.arbitro.perfil} (${data.arbitro.impacto_tarjetas_pct >= 0 ? '+' : ''}${data.arbitro.impacto_tarjetas_pct.toFixed(1)}% tarj.)` : 'Árbitro: Sin confirmar · Impacto neutro (0%)'}<Icon name="info" size={12} /></button><span>{data?.simulaciones != null ? data.simulaciones.toLocaleString('es-ES') : '—'} sims · {fmt(data?.tiempo_ejecucion, 2)}s</span></div><details><summary>Detalle técnico</summary><div><strong>Motor y ajuste dinámico del XI</strong><p>Dispositivo: <b>{data?.compute_backend || meta?.compute_backend || 'CPU (NumPy)'}</b></p>{data?.xi_impact && <ul><li>FC Barcelona XI: Ataque {data.xi_impact.barca.attack_pct >= 0 ? '+' : ''}{data.xi_impact.barca.attack_pct.toFixed(1)}% · Defensa {data.xi_impact.barca.defense_pct >= 0 ? '+' : ''}{data.xi_impact.barca.defense_pct.toFixed(1)}% · Tiros {data.xi_impact.barca.shots_pct >= 0 ? '+' : ''}{data.xi_impact.barca.shots_pct.toFixed(1)}% · Tarjetas {data.xi_impact.barca.cards_pct >= 0 ? '+' : ''}{data.xi_impact.barca.cards_pct.toFixed(1)}%</li><li>{data.rival.nombre} XI: Ataque {data.xi_impact.rival.attack_pct >= 0 ? '+' : ''}{data.xi_impact.rival.attack_pct.toFixed(1)}% · Defensa {data.xi_impact.rival.defense_pct >= 0 ? '+' : ''}{data.xi_impact.rival.defense_pct.toFixed(1)}% · Tiros {data.xi_impact.rival.shots_pct >= 0 ? '+' : ''}{data.xi_impact.rival.shots_pct.toFixed(1)}% · Tarjetas {data.xi_impact.rival.cards_pct >= 0 ? '+' : ''}{data.xi_impact.rival.cards_pct.toFixed(1)}%</li></ul>}<strong>Fuentes recibidas del servidor</strong>{data?.fuentes.length ? <ul>{data.fuentes.map((source, i) => <li key={i}>{source}</li>)}</ul> : <p>El servidor aún no ha proporcionado fuentes.</p>}<p>Los estados de alineación, árbitro y tiempo de ejecución se muestran tal como los devuelve la API. Una probabilidad no garantiza un resultado.</p></div></details></div>
            </div>
          </>
        )}

        {workspace === 'analizar' && (
          <>
            {customMatch && (
              <div className="controls card sp-analyze-controls">
                <label className="rival-control"><span>Rival <small>(LaLiga)</small></span><div className="select-with-logo"><Logo team={meta?.equipos.find(t => t.id === opponent)} /><select disabled={!meta} value={opponent} onChange={e => { const nextOpp = e.target.value; setActiveEventId(null); setActiveCompSlug('esp.1'); setOpponent(nextOpp); restoreMatchOrClear(nextOpp, venue === 'local', null) }}><option value="" disabled>{connecting ? 'Cargando equipos…' : 'Selecciona un rival'}</option>{meta?.equipos.filter(t => t.id !== meta.barca_id).map(t => <option key={t.id} value={t.id}>{t.nombre}</option>)}</select></div></label>
                <div className="venue-control"><span className="control-label">Condición del Barça</span><div className="segmented">{['local', 'visitante'].map(v => <button key={v} className={venue === v ? 'active' : ''} onClick={() => { setActiveEventId(null); setVenue(v); restoreMatchOrClear(opponent, v === 'local', null) }}>{v === 'local' ? 'Local' : 'Visitante'}</button>)}</div></div>
                <div className="control-actions"><button type="button" className="button secondary" onClick={exitCustomMatch}>Volver al partido</button></div>
              </div>
            )}
            <div className="sp-analyze-banner card">
              <div className="sp-ab-meta-row">
                <div className="sp-ab-meta">
                  <span>{(activeScheduleObj?.competition_name || (customMatch ? 'PARTIDO PERSONALIZADO' : 'LALIGA')).toUpperCase()}</span>
                  {activeScheduleObj?.round_label && <><span>·</span><span>{activeScheduleObj.round_label}</span></>}
                  {activeScheduleObj?.date_iso && <><span>·</span><span>{formatMadridDate(activeScheduleObj.date_iso)}</span></>}
                  {activeScheduleObj?.venue && <><span>·</span><span>{activeScheduleObj.venue}</span></>}
                </div>
                {!customMatch && (
                  <button type="button" className="button secondary sp-custom-toggle" onClick={openCustomMatch}>
                    Partido personalizado
                  </button>
                )}
              </div>
              <div className="sp-ab-teams">
                <div className="sp-ab-side home">
                  <strong>{displayHome.nombre}</strong>
                  <Logo team={displayHome} />
                </div>
                <div className="sp-ab-center">
                  {activeScheduleObj?.status === 'played' && activeScheduleObj.home_score != null && activeScheduleObj.away_score != null
                    ? <strong>{activeScheduleObj.home_score} – {activeScheduleObj.away_score}</strong>
                    : <span>vs</span>}
                </div>
                <div className="sp-ab-side away">
                  <Logo team={displayAway} />
                  <strong>{displayAway.nombre}</strong>
                </div>
              </div>
              <nav className="sp-subtabs" role="tablist" aria-label="Secciones de análisis">
                {analyzeTabs.map(sec => (
                  <button
                    key={sec}
                    type="button"
                    role="tab"
                    aria-selected={analyzeTab === sec}
                    className={analyzeTab === sec ? 'active' : ''}
                    onClick={() => setAnalyzeTab(sec)}
                  >
                    {sec}
                  </button>
                ))}
              </nav>
            </div>
          </>
        )}
      </section>

      {workspace === 'analizar' && analyzeTab === 'Gráficas y Picks' && (
        <ScoutAnalyzePanel
          scout={scoutData}
          simData={data}
          loading={scoutLoading}
          onSavePick={addSavedPick}
        />
      )}

      {workspace === 'analizar' && analyzeTab === 'Alineación' && (
        <AnalyzeLineupPanel
          data={analyzeLineup}
          loading={analyzeLineupLoading}
          error={analyzeLineupError}
          onRetry={() => setAnalyzeLineupReload(n => n + 1)}
          apiBase={base}
          competitionSlug={activeCompSlug || 'esp.1'}
          simData={data}
          onSavePick={addSavedPick}
        />
      )}

      {workspace === 'analizar' && analyzeTab === 'Duelo' && <ScoutDuelPanel scout={scoutData} />}

      {workspace === 'analizar' && analyzeTab === 'Clasificación' && <ScoutStandingsPanel scout={scoutData} />}

      {workspace === 'simular' && (
      <section className="lineup-section">
        <div className="pitch-card card"><div className="section-heading"><div><span className="mini-bar" /><h2>Las dos alineaciones</h2>{hasPendingChanges && <span className="edited-xi-badge">XI editado</span>}</div><Icon name="pitch" size={17} /></div><div className="pitch-toolbar"><div className="pitch-filters segmented">{['Ambos XI', 'Solo Barça', 'Solo Rival'].map(f => <button key={f} className={pitchFilter === f ? 'active' : ''} onClick={() => setPitchFilter(f)}>{f}</button>)}</div><button type="button" className="refresh-lineup-btn" disabled={!meta || !opponent || loading} onClick={refreshLineupFromInternet}><Icon name="refresh" size={12} />{refreshingLineup ? 'Actualizando…' : 'Refrescar alineación'}</button></div>
          <div className="formation-header">{teamList.length ? teamList.map(team => <div key={team.id}><span>{team.nombre} <b>{team.formacion || 'Sin formación'}</b></span><Status state={team.alineacion_estado} /></div>) : <div><span>Local <b>vs</b> Visitante</span><span>Formaciones pendientes</span></div>}</div>
          <div className={`pitch ${pitchFilter !== 'Ambos XI' ? 'single-team' : ''}`}><div className="pitch-markings"><div className="pitch-outline" /><div className="halfway" /><div className="center-circle" /><div className="center-dot" /><div className="penalty-area top" /><div className="penalty-area bottom" /><div className="goal-area top" /><div className="goal-area bottom" /><div className="penalty-arc top" /><div className="penalty-arc bottom" /></div>
            {!data && <div className="pitch-empty"><span className="pitch-empty-icon"><Icon name="pitch" size={28} /></span><h3>El partido empieza con los datos.</h3><p>Conecta el servidor y ejecuta una simulación para ver los dos equipos sobre el campo.</p><span>LOCAL <i /> VISITANTE</span></div>}
            {teamList.map((team, teamIndex) => {
              const both = pitchFilter === 'Ambos XI'
              const isAway = both && teamIndex === 1
              return <div key={team.id}>{positions(team, isAway, both).map(({ player, x, y }) => {
                const isGk = player.posicion === 'GK'
                const goal = isGk ? player.mercados[gkMarkets[0]]?.probabilidad : player.mercados[markets[0]]?.probabilidad
                const subProb = isGk ? player.mercados[gkMarkets[1]]?.probabilidad : player.mercados['+0.5 Tiros Puerta']?.probabilidad
                const subTag = isGk ? 'Par' : 'TaP'
                const key = playerKey(team, player)
                return <button key={key} className={`player-node ${selected === key ? 'selected' : ''} ${manual.some(m => playerKey(m.team, m.player) === key) ? 'excluded' : ''}`} style={{ left: `${x.toFixed(2)}%`, top: `${y.toFixed(2)}%` }} onClick={() => setSelected(key)} aria-label={`Ver ${player.nombre}, ${team.nombre}`} aria-pressed={selected === key}><span className="player-avatar"><Portrait player={player} />{player.jersey && <span className="jersey-badge">{player.jersey}</span>}<span className={`goal-badge ${goal != null && goal >= (isGk ? 45 : 70) ? 'high' : goal != null && goal >= (isGk ? 30 : 45) ? 'medium' : ''}`}>{fmt(goal, 0)}{goal != null && '%'}</span></span><span className="player-name">{player.nombre_corto}</span><span className="player-target">{subTag} {fmt(subProb, 0)}{subProb != null && '%'}</span></button>
              })}{!team.titulares.length && <span className={`team-unavailable team-unavailable-${teamIndex}`}>{team.nombre}: titulares no disponibles</span>}</div>
            })}
          </div><div className="pitch-footer"><span><i /> Probabilidad de gol</span><span>TaP: tiros a puerta</span><span>Selecciona cualquier jugador</span></div>
        </div>
        <div className="detail-column">
          <div className="player-card card">{detail ? (() => {
            const isInjured = unavailable(detail)
            const autoMatch = detail.team.bajas.find(b => b.nombre === detail.player.nombre || b.id === detail.player.id)
            const injLabel = autoMatch?.estado === 'sancionado' ? 'Sancionado' : 'Lesionado'
            return <><div className="player-detail-header"><Portrait player={detail.player} className="detail-photo" /><div className="player-heading"><h2>{detail.player.nombre}</h2><div className="player-club"><Logo team={detail.team} />{detail.team.nombre}</div><p>{detail.player.jersey && `#${detail.player.jersey} · `}{detail.player.tactical_role || detail.player.posicion || 'Posición sin confirmar'} · {fmt(detail.player.minutos, 0)} min</p></div><div className="player-actions">{detail.starter && <button type="button" className="swap-button" onClick={() => setSwapOpen(o => !o)}>Cambiar jugador</button>}<button type="button" className={`avail-toggle ${isInjured ? 'injured' : 'available'}`} onClick={() => toggleDetailAvailability(detail)} title={isInjured ? 'Clic para dar el alta (Disponible)' : 'Clic para marcar como baja'}><i />{isInjured ? injLabel : 'Disponible'}</button></div></div>{detail.starter ? <Status state={detail.player.estado || detail.team.alineacion_estado} starter /> : <span className="bench-label">Suplente</span>}</>
          })() : <div className="player-placeholder"><span className="avatar-placeholder">—</span><div><h2>Detalle del jugador</h2><p>Selecciona un titular o un suplente de cualquier equipo.</p></div></div>}
          {detail && swapOpen && detail.starter && (() => {
            const team = detail.team
            const starterNames = new Set(team.titulares.map(p => p.nombre))
            const manualExcluded = new Set(manual.filter(m => m.team.id === team.id).map(m => m.player.nombre))
            const recoveredSet = new Set(altas.filter(a => a.teamId === team.id).map(a => a.nombre))
            const recoveredExtras: Player[] = altas
              .filter(a => a.teamId === team.id && !team.plantilla.some(p => p.nombre === a.nombre) && !starterNames.has(a.nombre))
              .map(a => ({ id: a.id || a.nombre, nombre: a.nombre, nombre_corto: a.nombre, short_name: a.nombre, jersey: '', posicion: 'M', formation_place: null, tactical_role: '', line_index: null, slot_ratio: null, headshot_url: '', minutos: 0, estado: null, fila: null, orden: null, mercados: {} }))
            const benchAndSquad = [...team.plantilla.filter(p => !starterNames.has(p.nombre) && !manualExcluded.has(p.nombre)), ...recoveredExtras]
            const otherStarters = team.titulares.filter(p => p.nombre !== detail.player.nombre)
            return (
              <div className="swap-popover">
                <div className="swap-popover-head">
                  <strong>Sustituir a {detail.player.short_name || detail.player.nombre_corto}</strong>
                  <button type="button" onClick={() => setSwapOpen(false)} aria-label="Cerrar selector"><Icon name="close" size={12} /></button>
                </div>
                <div className="swap-group-title">Suplentes y plantilla disponible</div>
                <div className="swap-list">
                  {benchAndSquad.length ? benchAndSquad.map(cand => (
                    <button key={cand.nombre} type="button" className="swap-option" onClick={() => applyLocalSwap(team, detail.player, cand)}>
                      <Portrait player={cand} />
                      <span className="swap-option-info">
                        <b>{cand.jersey ? `#${cand.jersey} ` : ''}{cand.nombre}</b>
                        <small>{cand.posicion || 'JUG'}</small>
                      </span>
                      {recoveredSet.has(cand.nombre) && <em className="recovered-pill">Recuperado</em>}
                    </button>
                  )) : <span className="muted">Sin suplentes disponibles</span>}
                </div>
                <div className="swap-group-title">Intercambiar posición con titular</div>
                <div className="swap-list">
                  {otherStarters.map(st => (
                    <button key={st.nombre} type="button" className="swap-option" onClick={() => applyLocalSwap(team, detail.player, st)}>
                      <Portrait player={st} />
                      <span className="swap-option-info">
                        <b>{st.jersey ? `#${st.jersey} ` : ''}{st.short_name || st.nombre_corto}</b>
                        <small>{st.tactical_role || st.posicion}</small>
                      </span>
                      <em className="swap-pill">Intercambiar</em>
                    </button>
                  ))}
                </div>
              </div>
            )
          })()}
          {hasUnappliedChanges && <button type="button" className="apply-button pending-apply" onClick={simulate} disabled={loading}>Aplicar cambios y Re-simular<Icon name="arrow" size={13} /></button>}
            <div className="player-stats">{(detail?.player.posicion === 'GK' ? gkMarkets : markets).map(title => <MetricView key={title} title={title} metric={detail?.player.mercados[title]} mini />)}</div><div className="player-note"><Icon name="info" size={12} />Probabilidades y minutos recibidos del servidor.</div>
          </div>
          <div className="exclusions-card card"><div className="small-heading"><h2>Bajas y disponibilidad</h2><span className="count">{autoBajas.length + manual.length}</span></div><div className="exclusions-content"><h3>Bajas detectadas por club</h3>{data ? <div className="bajas-clubs">{[data.barca, data.rival].map(t => {
            const teamAltas = altas.filter(a => a.teamId === t.id)
            const merged = [
              ...t.bajas.map(b => ({ ...b, isRecovered: teamAltas.some(a => a.nombre === b.nombre) })),
              ...teamAltas.filter(a => !t.bajas.some(b => b.nombre === a.nombre)).map(a => ({ id: a.id, nombre: a.nombre, motivo: a.motivo || 'Recuperado manualmente', estado: a.estado || 'lesionado', isRecovered: true })),
            ]
            const sorted = [...merged].sort((a, b) => {
              const pa = a.isRecovered ? BAJA_PRIORITY.disponible : (BAJA_PRIORITY[(a.estado || 'lesionado').toLowerCase()] ?? 9)
              const pb = b.isRecovered ? BAJA_PRIORITY.disponible : (BAJA_PRIORITY[(b.estado || 'lesionado').toLowerCase()] ?? 9)
              return pa - pb
            })
            return (
              <div key={t.id} className="bajas-club-block">
                <div className="bajas-club-header">
                  <Logo team={t} />
                  <span>{t.nombre}</span>
                  <small>{sorted.filter(x => !x.isRecovered).length}</small>
                </div>
                {sorted.length ? (
                  <div className="bajas-list">
                    {sorted.map(b => {
                      const st = (b.estado || 'lesionado').toLowerCase()
                      const stLbl = b.isRecovered ? 'Disponible' : st === 'sancionado' ? 'Sancionado' : st === 'duda' ? 'Duda' : 'Lesionado'
                      return (
                        <div key={`${t.id}:${b.id}`} className="baja-row" title={b.motivo || 'Motivo no informado'}>
                          <div className="baja-player">
                            <strong>{b.nombre}</strong>
                            <span className="baja-reason">{b.motivo || 'Motivo no informado'}</span>
                          </div>
                          <button
                            type="button"
                            className={`avail-toggle ${b.isRecovered ? 'available' : 'injured'}`}
                            onClick={() => toggleBajaRow(t, b)}
                            title={b.isRecovered ? 'Clic para volver a marcar como baja' : 'Clic para dar el alta (Disponible)'}
                          >
                            <i />{stLbl}
                          </button>
                        </div>
                      )
                    })}
                  </div>
                ) : (
                  <p className="muted">Sin bajas detectadas.</p>
                )}
              </div>
            )
          })}</div> : <p className="muted">Pendiente de información del servidor.</p>}
          <h3>Bajas manuales</h3><div className="search-box"><Icon name="search" size={14} /><input aria-label="Buscar jugador para excluir" placeholder="Buscar en ambos equipos…" value={search} disabled={!data} onChange={e => setSearch(e.target.value)} />{search && <div className="search-results">{searchResults.length ? searchResults.map(m => <button key={playerKey(m.team, m.player)} onClick={() => addManual(m)}>{m.player.nombre}<small>{m.team.nombre}</small></button>) : <span>Sin coincidencias disponibles</span>}</div>}</div><div className="excluded-chips">{manual.map(m => <span key={playerKey(m.team, m.player)}>{m.player.nombre}<button type="button" aria-label={`Quitar baja de ${m.player.nombre}`} onClick={() => removeManual(m)}><Icon name="close" size={11} /></button></span>)}</div><button className="apply-button" onClick={simulate} disabled={!data || loading}>Aplicar y Re-simular<Icon name="arrow" size={13} /></button></div></div>
          <div className="substitutes-card card"><div className="small-heading"><h2>Banquillos</h2><span>Minutos esperados</span></div><div className="bench-tabs segmented">{[['barca', 'Suplentes Barça'], ['rival', 'Suplentes Rival']].map(([value, label]) => <button key={value} className={bench === value ? 'active' : ''} onClick={() => { setBench(value); setBenchPromoteId(null) }}>{label}</button>)}</div><div className="bench-list">{benchTeam?.suplentes.length ? benchTeam.suplentes.map(player => {
            const pKey = playerKey(benchTeam, player)
            const isPicking = benchPromoteId === pKey
            return (
              <div key={player.id} className="substitute-wrap">
                <div className={`substitute ${selected === pKey ? 'active' : ''}`}>
                  <button type="button" className="substitute-main" onClick={() => setSelected(pKey)}>
                    <Portrait player={player} />
                    <span className="substitute-info"><strong>{player.short_name || player.nombre_corto}</strong><small>{player.posicion} · {fmt(player.minutos, 0)}m</small></span>
                    <span><b>{fmt(player.mercados[player.posicion === 'GK' ? gkMarkets[0] : markets[0]]?.probabilidad, 0)}%</b> {player.posicion === 'GK' ? 'P.Cero' : 'Gol'}</span>
                    <span><b>{fmt(player.mercados[player.posicion === 'GK' ? gkMarkets[1] : '+0.5 Tiros Puerta']?.probabilidad, 0)}%</b> {player.posicion === 'GK' ? 'Par' : 'TaP'}</span>
                  </button>
                  <div className="substitute-actions">
                    <button type="button" className="sub-action-btn promote" onClick={() => setBenchPromoteId(isPicking ? null : pKey)}>Poner de titular</button>
                    <button type="button" className="sub-action-btn injure" onClick={() => addManual({ team: benchTeam, player, starter: false })}>Baja</button>
                  </div>
                </div>
                {isPicking && (
                  <div className="bench-promote-picker">
                    <span>Sustituir a:</span>
                    <div className="bench-promote-list">
                      {benchTeam.titulares.map(st => (
                        <button key={st.nombre} type="button" onClick={() => applyLocalSwap(benchTeam, st, player)}>
                          {st.short_name || st.nombre_corto} <small>({st.tactical_role || st.posicion})</small>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )
          }) : <Empty title="Sin suplentes disponibles" text="El banquillo aparecerá con la respuesta de la API." />}</div></div>
        </div>
      </section>
      )}

      {workspace === 'simular' && (
      <section className="statistics-section"><div className="statistics-heading"><div><span className="eyebrow">SIMULACIÓN MONTE CARLO</span><h2>Cada probabilidad, en perspectiva.</h2></div><div className="probability-legend"><span><i className="green" />≥ 70%</span><span><i className="amber" />45–69.9%</span><span><i className="red" />&lt; 45%</span></div></div><div className="tabs" role="tablist" aria-label="Categorías de estadísticas">{simTabs.map(t => <button key={t} role="tab" aria-selected={tab === t} className={t === tab ? 'active' : ''} onClick={() => setTab(t)}>{t}</button>)}</div>
        <div role="tabpanel" aria-label={tab}>
          {tab === 'Jugadores' ? <><div className="players-filters"><label>Equipo<select value={playersFilter} onChange={e => setPlayersFilter(e.target.value)}>{['FC Barcelona', 'Rival', 'Ambos'].map(f => <option key={f}>{f}</option>)}</select></label><label>Mercado<select value={market} onChange={e => setMarket(e.target.value)}>{['+0.5 Gol', '+0.5 Asistencia', 'Gol o Asistencia', '+0.5 Tiros Puerta', '+1.5 Tiros', '+0.5 Faltas', '+0.5 Tarjeta'].map(m => <option key={m}>{m}</option>)}</select></label></div>{marketPlayers.length ? <div className="metrics-grid">{marketPlayers.map(m => <MetricView key={playerKey(m.team, m.player)} title={m.player.nombre_corto} metric={m.player.mercados[market]}><button className="metric-player" onClick={() => setSelected(playerKey(m.team, m.player))} aria-label={`Ver detalle de ${m.player.nombre}`}><Portrait player={m.player} /><span>{m.team.nombre}</span></button></MetricView>)}</div> : <Empty title="Todavía no hay jugadores disponibles" text="Ejecuta una simulación para ver las probabilidades por jugador." />}</> : stats?.length ? <div className="metrics-grid">{stats.map((metric, i) => <MetricView key={`${metric.titulo}:${i}`} metric={metric} liveOdds={liveOdds} onPickOdd={(odd, prob, bookie) => { setOdds(odd.toFixed(2)); if (prob != null) setEvProbability(prob.toFixed(1)); setWorkspace('picks'); setToast(`Cuota de ${bookie} (@${odd.toFixed(2)}) enviada a Calculadora EV`) }} />)}</div> : <div className="statistics-empty card"><Empty title={data ? 'El servidor no ha enviado este mercado' : 'Las probabilidades llegan al simular'} text={data ? 'No se calcularán estadísticas que no estén en la respuesta.' : 'Pulsa Simular para calcular cuotas justas en Monte Carlo.'} icon="pitch" /></div>}
        </div><div className="stats-footnote"><span><Icon name="info" size={13} />Datos del motor Monte Carlo. Una probabilidad no garantiza un resultado.</span><span><i className={data ? 'green' : ''} />{data ? 'Respuesta recibida' : 'Esperando simulación'}</span></div>
      </section>
      )}

      {workspace === 'analizar' && analyzeTab === 'Partido jugado' && (() => {
            const playedList = [...(schedule?.played || [])].sort((a, b) => b.date_iso.localeCompare(a.date_iso))
            return (
              <div className="played-panel">
                <div className="played-toolbar card">
                  <label>
                    <span>Partido finalizado</span>
                    <select
                      disabled={!playedList.length || playedLoading}
                      value={playedEventId}
                      onChange={e => {
                        const chosen = playedList.find(m => m.event_id === e.target.value)
                        if (chosen) {
                          setPlayedEventId(chosen.event_id)
                          setPlayedCompSlug(chosen.competition_slug)
                        }
                      }}
                    >
                      {!playedList.length && <option value="">Sin partidos jugados disponibles</option>}
                      {playedList.map(m => (
                        <option key={m.event_id} value={m.event_id}>
                          {`${m.home_team} ${m.home_score ?? '–'}-${m.away_score ?? '–'} ${m.away_team} · ${m.competition_name} (${formatMadridDate(m.date_iso)})`}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>

                {playedLoading ? (
                  <div className="statistics-empty card"><Empty title="Cargando estadísticas reales del partido…" text="Consultando boxscore, posesión, tiros, pases, faltas y eventos clave." icon="pitch" /></div>
                ) : playedError ? (
                  <div className="statistics-empty card"><Empty title="No se pudieron cargar las estadísticas" text={playedError} icon="pitch" /></div>
                ) : playedStats && playedStats.stats.length ? (
                  <div className="played-card card">
                    <div className="played-header">
                      <div className="played-meta">
                        <span>{playedStats.competition_name}</span>
                        <span>·</span>
                        <span>{formatMadridDate(playedStats.date_iso)}</span>
                        {playedStats.venue && <><span>·</span><span>{playedStats.venue}</span></>}
                        {playedStats.referee && <><span>·</span><span>Árbitro: {playedStats.referee}</span></>}
                      </div>
                      <div className="played-scoreline">
                        <div className="played-side home">
                          <span>{playedStats.home.nombre}</span>
                          <SafeImage src={playedStats.home.logo_url} name={playedStats.home.nombre} fallback={initials(playedStats.home.nombre)} className="club-logo" apiBase={base} />
                        </div>
                        <div className="played-score-box">
                          <strong>{playedStats.home.score ?? '—'}</strong>
                          <span>–</span>
                          <strong>{playedStats.away.score ?? '—'}</strong>
                        </div>
                        <div className="played-side away">
                          <SafeImage src={playedStats.away.logo_url} name={playedStats.away.nombre} fallback={initials(playedStats.away.nombre)} className="club-logo" apiBase={base} />
                          <span>{playedStats.away.nombre}</span>
                        </div>
                      </div>
                    </div>

                    {playedStats.events.length > 0 && (
                      <div className="played-events">
                        <h3>Eventos clave</h3>
                        <div className="played-events-list">
                          {playedStats.events.map((ev, idx) => (
                            <div key={idx} className={`played-event-row ${ev.kind}`}>
                              <span className="ev-min">{ev.minute || '—'}</span>
                              <span className={`ev-badge ${ev.kind}`}>{ev.kind === 'goal' ? 'GOL' : ev.kind === 'red' ? 'ROJA' : 'AMARILLA'}</span>
                              <span className="ev-team">{ev.team}</span>
                              <span className="ev-text">{ev.text}</span>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    <div className="played-stats-list">
                      <h3>Estadísticas completas del partido</h3>
                      {playedStats.stats.map(row => {
                        const tot = Math.max(1e-6, row.home_num + row.away_num)
                        const homePct = (row.home_num / tot) * 100
                        const awayPct = (row.away_num / tot) * 100
                        return (
                          <div key={row.label} className="played-stat-row">
                            <div className="played-stat-values">
                              <strong className={row.home_num >= row.away_num ? 'lead' : ''}>{row.home}</strong>
                              <span>{row.label}</span>
                              <strong className={row.away_num >= row.home_num ? 'lead' : ''}>{row.away}</strong>
                            </div>
                            <div className="played-stat-bars">
                              <div className="bar-left"><i style={{ width: `${homePct.toFixed(1)}%` }} className={row.home_num >= row.away_num ? 'active' : ''} /></div>
                              <div className="bar-right"><i style={{ width: `${awayPct.toFixed(1)}%` }} className={row.away_num >= row.home_num ? 'active' : ''} /></div>
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  </div>
                ) : (
                  <div className="statistics-empty card"><Empty title="Sin estadísticas disponibles" text="Selecciona un partido finalizado para consultar sus estadísticas completas." icon="pitch" /></div>
                )}
              </div>
            )
      })()}

      {workspace === 'picks' && (
        <div className="sp-picks-ev-stack">
          <div className="sp-card sp-saved-picks-card">
            <div className="sp-side-head">
              <h3>Mis picks guardados</h3>
              <small>{savedPicks.length} {savedPicks.length === 1 ? 'pick' : 'picks'}</small>
            </div>
            {savedPicks.length > 0 && (() => {
              const won = savedPicks.filter(p => p.status === 'won').length
              const lost = savedPicks.filter(p => p.status === 'lost').length
              const pending = savedPicks.length - won - lost
              const resolved = won + lost
              const acc = resolved > 0 ? Math.round((won / resolved) * 100) : null
              return (
                <div className="sp-pick-summary">
                  <span>Ganados <b className="txt-green">{won}</b></span>
                  <span>Perdidos <b className="txt-red">{lost}</b></span>
                  <span>Pendientes <b>{pending}</b></span>
                  <span>Acierto <b className={acc == null ? '' : acc >= 60 ? 'txt-green' : 'txt-amber'}>{acc == null ? '—' : `${acc}%`}</b></span>
                </div>
              )
            })()}
            {savedPicks.length ? (
              <div className="sp-saved-list">
                {savedPicks.map(p => {
                  const curStatus = p.status || 'pending'
                  return (
                    <div key={p.id} className={`sp-saved-row is-${curStatus}`}>
                      <div className="sp-saved-info">
                        <strong>{p.selectionLabel || `${p.marketLabel} · ${p.direction === 'over' ? 'Más de' : 'Menos de'} ${p.line}`}</strong>
                        <small>{p.matchTitle} · {p.createdAt}</small>
                      </div>
                      <div className="sp-saved-stats">
                        {p.total > 0 && (
                          <span className={p.hitRatePct >= 70 ? 'txt-green' : p.hitRatePct >= 45 ? 'txt-amber' : 'txt-red'}>
                            Histórico {p.hitRatePct}% ({p.hits}/{p.total})
                          </span>
                        )}
                        {p.mcProb != null && <span>MC {p.mcProb.toFixed(1)}% {p.mcOdds != null ? `(@${p.mcOdds.toFixed(2)})` : ''}</span>}
                      </div>
                      <div className="sp-pick-status-group" role="group" aria-label="Estado del pick">
                        {([['pending', 'Pend.'], ['won', 'Ganado'], ['lost', 'Perdido']] as const).map(([st, lbl]) => (
                          <button
                            key={st}
                            type="button"
                            className={`sp-pick-st-btn st-${st} ${curStatus === st ? 'active' : ''}`}
                            onClick={() => updateSavedPickStatus(p.id, st)}
                          >
                            {lbl}
                          </button>
                        ))}
                      </div>
                      <button type="button" className="sp-del-pick" onClick={() => removeSavedPick(p.id)} aria-label="Eliminar pick">
                        <Icon name="close" size={13} />
                      </button>
                    </div>
                  )
                })}
              </div>
            ) : (
              <p className="sp-muted-note">Todavía no has guardado ningún pick desde "Arma tu pick" en Analizar.</p>
            )}
          </div>
          <div className="ev-card card">
            <div>
              <h3>Calculadora EV (¿Hay valor en la cuota?)</h3>
              <p>Introduce una probabilidad y una cuota para calcular su valor esperado.</p>
              <div className="live-odds-bar">
                <span className={`live-odds-pill ${liveOdds?.winamax.status === 'connected' ? 'is-live' : ''}`} title={liveOdds?.winamax.reason || liveOdds?.message || ''}>
                  <i /> Winamax: {liveOdds?.winamax.status === 'connected' ? `${Object.keys(liveOdds.winamax.odds).length} líneas` : liveOdds?.winamax.status === 'missing_key' ? 'Requiere ODDS_API_KEY' : 'Sin cuota'}
                  {liveOdds?.credits_remaining != null && <> · {liveOdds.credits_remaining} créd.</>}
                  {liveOdds?.fetched_at && formatOddsAge(liveOdds.fetched_at) && <> · {formatOddsAge(liveOdds.fetched_at)}</>}
                </span>
                <span className="live-odds-pill" title={liveOdds?.pokerstars.reason || ''}>
                  <i /> PokerStars: No soportado por API pública
                </span>
                <button type="button" className="button secondary live-odds-refresh" disabled={liveOddsLoading || !opponent} onClick={() => { forceOddsRefreshRef.current = true; setLiveOddsTick(t => t + 1) }}>
                  <Icon name="refresh" size={12} />{liveOddsLoading ? 'Actualizando…' : 'Refrescar cuotas'}
                </button>
              </div>
            </div>
            <label>Probabilidad (%)<input type="number" min="0" max="100" step=".1" value={evProbability} onChange={e => setEvProbability(e.target.value)} placeholder="0–100" /></label>
            <label>Cuota ofrecida<input type="number" min="1" step=".01" value={odds} onChange={e => setOdds(e.target.value)} placeholder="@0.00" /></label>
            <div className={`ev-result ${ev != null && ev >= 0 ? 'positive' : ''}`}><span>Valor esperado</span><strong>{ev == null ? '—' : `${ev.toFixed(2)}%`}</strong><small>Por cada 100 € de referencia</small></div>
          </div>
        </div>
      )}
    </main><footer className="site-footer"><span className="footer-brand">barça<span>predict</span></span><span>El fútbol es impredecible. Entenderlo, no tanto.</span><span>Analítica independiente</span></footer></div>
    {refModalOpen && data?.arbitro && <RefereeModal referee={data.arbitro} onClose={() => setRefModalOpen(false)} />}
    {toast && <div className="toast" role="status"><Icon name="check" size={15} />{toast}<button aria-label="Cerrar notificación" onClick={() => setToast('')}><Icon name="close" size={13} /></button></div>}
  </div>
}
