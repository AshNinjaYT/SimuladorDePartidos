export type LineupStatus = 'confirmada' | 'probable' | null
export type Metric = { titulo: string; probabilidad: number | null; cuota: number | null; media: number | null }
export type Player = {
  id: string; nombre: string; nombre_corto: string; short_name: string; jersey: string; posicion: string
  formation_place: number | null; tactical_role: string; line_index: number | null; slot_ratio: number | null
  headshot_url: string; minutos: number | null; estado: LineupStatus
  fila: number | null; orden: number | null; mercados: Record<string, Metric>
}
export type Team = {
  id: string; nombre: string; logo_url: string; formacion: string; alineacion_estado: LineupStatus
  titulares: Player[]; suplentes: Player[]; plantilla: Player[]; bajas: { id: string; nombre: string; estado?: string; motivo: string; fuente?: string }[]
}
export type Meta = { equipos: { id: string; nombre: string; logo_url: string }[]; barca_id: string; gpu_available?: boolean; compute_backend?: string }
export type TeamXIImpact = { attack_pct: number; defense_pct: number; shots_pct: number; cards_pct: number }
export type ScheduleMatch = {
  event_id: string
  competition_slug: string
  competition_name: string
  competition_logo: string
  round_label: string
  date_iso: string
  status: 'played' | 'live' | 'upcoming'
  barca_es_local: boolean
  home_team: string
  away_team: string
  home_logo: string
  away_logo: string
  rival_name: string
  rival_id: string
  rival_logo: string
  venue: string
  home_score: number | null
  away_score: number | null
  barca_result: 'W' | 'D' | 'L' | null
}
export type CompetitionSummary = {
  slug: string
  name: string
  logo: string
  played_count: number
  upcoming_count: number
}
export type ScheduleData = {
  competitions: CompetitionSummary[]
  next_match: ScheduleMatch | null
  upcoming: ScheduleMatch[]
  played: ScheduleMatch[]
  by_competition: Record<string, { slug: string; name: string; logo: string; upcoming: ScheduleMatch[]; played: ScheduleMatch[] }>
}
export type RefereeProfile = {
  estado: 'confirmado' | 'sin_confirmar'
  nombre: string
  fuente_designacion: string
  fuente_estadisticas: string
  comite: string | null
  foto_url: string | null
  perfil: string
  partidos_muestra: number
  amarillas_por_partido: number | null
  rojas_por_partido: number | null
  tarjetas_totales_por_partido: number | null
  tarjetas_media_liga: number
  faltas_por_partido: number | null
  faltas_media_liga: number
  penaltis_por_partido: number | null
  factor_tarjetas: number
  factor_faltas: number
  impacto_tarjetas_pct: number
  delta_tarjetas_partido: number
  explicacion_impacto: string
  balance_barca: {
    partidos: number
    ganados: number
    empatados: number
    perdidos: number
    amarillas_barca?: number
    amarillas_rival?: number
  } | null
}
export type Simulation = {
  event_id: string | null
  competition_name: string
  competition_slug: string
  match_status: 'played' | 'live' | 'upcoming'
  real_home_score: number | null
  real_away_score: number | null
  match_date: string | null
  barca: Team; rival: Team; barca_local: boolean; alineacion_estado: LineupStatus; alineacion_fuente: string | null
  arbitro_estado: 'confirmado' | 'sin_confirmar'
  arbitro_nombre: string; arbitro: RefereeProfile | null; factor_arbitro: number | null
  xg: { local: number | null; visitante: number | null }
  probabilidades: { local: number | null; empate: number | null; visitante: number | null }
  simulaciones: number | null; tiempo_ejecucion: number | null; fuentes: string[]
  compute_backend: string; xi_impact: { barca: TeamXIImpact; rival: TeamXIImpact } | null
  estadisticas: Record<string, Metric[]>; backtest: Metric[]
}
export type PlayedMatchStatRow = { label: string; home: string; away: string; home_num: number; away_num: number; is_pct: boolean }
export type PlayedMatchEvent = { minute: string; type: string; kind: 'goal' | 'yellow' | 'red'; team: string; is_home: boolean; text: string }
export type PlayedMatchStats = {
  event_id: string
  competition_name: string
  date_iso: string
  venue: string
  referee: string
  status: string
  home: { nombre: string; logo_url: string; score: number | null }
  away: { nombre: string; logo_url: string; score: number | null }
  stats: PlayedMatchStatRow[]
  events: PlayedMatchEvent[]
}
export type ScoutHistoryMatch = {
  date: string
  date_iso: string
  season: string
  opponent: string
  opponent_short: string
  opponent_logo: string
  is_home: boolean
  score: string
  result: 'W' | 'D' | 'L'
  goals_for: number
  goals_against: number
  ht_goals_for: number
  ht_goals_against: number
  h2_goals_for: number
  h2_goals_against: number
  shots_for: number
  shots_against: number
  sot_for: number
  sot_against: number
  corners_for: number
  corners_against: number
  fouls_for: number
  fouls_against: number
  yellows_for: number
  yellows_against: number
  reds_for: number
  reds_against: number
  cards_for: number
  cards_against: number
}
export type ScoutH2HMatch = ScoutHistoryMatch & {
  match_home: string
  match_away: string
  match_home_score: number
  match_away_score: number
  winner: 'home' | 'away' | 'draw'
}
export type StandingsRow = {
  rank: number
  team: string
  logo_url: string
  pj: number
  g: number
  e: number
  p: number
  gf: number
  gc: number
  dg: number
  pts: number
  form: ('W' | 'D' | 'L')[]
}
export type TeamRankMetric = {
  label: string
  avg: number
  rank: number
  total_teams: number
}
export interface SafePickItem {
  id: string
  entity_type: 'match' | 'team' | 'player'
  entity_name: string
  market_key: string
  market_label: string
  selection_label: string
  direction: 'over' | 'under'
  line: number
  outcome?: string | null
  scope: 'both' | 'home' | 'away'
  hit_rate: number
  hits: number
  total: number
  l5_rate: number
  l10_rate: number
  l20_rate: number
  est_odds: number
  confidence_tier: 'muy_alta' | 'alta'
  mc_prob?: number | null
  mc_odds?: number | null
}
export type ScoutAnalysisData = {
  home_team: string
  away_team: string
  home_logo: string
  away_logo: string
  home_history: ScoutHistoryMatch[]
  away_history: ScoutHistoryMatch[]
  h2h: ScoutH2HMatch[]
  standings: {
    all: StandingsRow[]
    home: StandingsRow[]
    away: StandingsRow[]
  }
  team_rankings: {
    home: { attack: TeamRankMetric[]; defense: TeamRankMetric[] }
    away: { attack: TeamRankMetric[]; defense: TeamRankMetric[] }
  }
  safe_picks: SafePickItem[]
  safe_picks_disclaimer: string
}
type Obj = Record<string, unknown>
function object(value: unknown): Obj {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Obj : {}
}
function text(value: unknown) { return typeof value === 'string' ? value : '' }
function id(value: unknown) { return typeof value === 'number' ? String(value) : text(value) }
function number(value: unknown): number | null { return typeof value === 'number' && Number.isFinite(value) ? value : null }
function array(value: unknown) { return Array.isArray(value) ? value : [] }
function status(value: unknown): LineupStatus { return value === 'confirmada' || value === 'probable' ? value : null }
function probability(value: unknown) { const n = number(value); return n !== null && n >= 0 && n <= 100 ? n : null }
export function parseMetric(value: unknown): Metric {
  const m = object(value)
  return { titulo: text(m.titulo), probabilidad: probability(m.probabilidad), cuota: number(m.cuota), media: number(m.media) }
}
function parsePlayer(value: unknown): Player {
  const p = object(value)
  const shortName = text(p.short_name) || text(p.nombre_corto) || text(p.nombre)
  return {
    id: id(p.id), nombre: text(p.nombre), nombre_corto: shortName, short_name: shortName,
    jersey: id(p.jersey), posicion: text(p.posicion),
    formation_place: number(p.formation_place),
    tactical_role: text(p.tactical_role) || text(p.posicion),
    line_index: number(p.line_index),
    slot_ratio: number(p.slot_ratio),
    headshot_url: text(p.headshot_url),
    minutos: number(p.minutos), estado: status(p.alineacion_estado), fila: number(p.fila), orden: number(p.orden),
    mercados: Object.fromEntries(Object.entries(object(p.mercados)).map(([key, val]) => [key, parseMetric(val)])),
  }
}
function parseTeam(value: unknown): Team {
  const t = object(value)
  if (!id(t.id) || !text(t.nombre)) throw new Error('La API no ha enviado la identidad de ambos equipos.')
  const titulares = array(t.titulares).map(parsePlayer).filter(p => p.id && p.nombre)
  const suplentes = array(t.suplentes).map(parsePlayer).filter(p => p.id && p.nombre)
  const parsedPlantilla = array(t.plantilla).map(parsePlayer).filter(p => p.id && p.nombre)
  return {
    id: id(t.id), nombre: text(t.nombre), logo_url: text(t.logo_url), formacion: text(t.formacion),
    alineacion_estado: status(t.alineacion_estado),
    titulares,
    suplentes,
    plantilla: parsedPlantilla.length ? parsedPlantilla : [...titulares, ...suplentes],
    bajas: array(t.bajas).map(v => { const b = object(v); return { id: id(b.id), nombre: text(b.nombre), estado: text(b.estado), motivo: text(b.motivo), fuente: text(b.fuente) } }),
  }
}
export function parseMeta(value: unknown): Meta {
  const m = object(value)
  const equipos = array(m.equipos).map(v => { const t = object(v); return { id: id(t.id), nombre: text(t.nombre), logo_url: text(t.logo_url) } }).filter(t => t.id && t.nombre)
  if (!equipos.length || !id(m.barca_id)) throw new Error('La respuesta de /api/meta no contiene equipos y barca_id válidos.')
  return { equipos, barca_id: id(m.barca_id), gpu_available: Boolean(m.gpu_available), compute_backend: text(m.compute_backend) || 'CPU (NumPy)' }
}
function parseImpact(v: unknown): TeamXIImpact {
  const o = object(v)
  return {
    attack_pct: number(o.attack_pct) ?? 0,
    defense_pct: number(o.defense_pct) ?? 0,
    shots_pct: number(o.shots_pct) ?? 0,
    cards_pct: number(o.cards_pct) ?? 0,
  }
}
export function parseSimulation(value: unknown): Simulation {
  const s = object(value), xg = object(s.xg), probabilities = object(s.probabilidades), xiRaw = object(s.xi_impact)
  if (typeof s.barca_local !== 'boolean') throw new Error('La API no ha indicado la condición local o visitante del Barça.')
  const barca = parseTeam(s.barca), rival = parseTeam(s.rival)
  // The optional top-level URLs are the same ones used by the scoreboard.
  barca.logo_url = text(s.barca_logo) || barca.logo_url
  rival.logo_url = text(s.rival_logo) || rival.logo_url
  return {
    event_id: text(s.event_id) || null,
    competition_name: text(s.competition_name) || 'LaLiga',
    competition_slug: text(s.competition_slug) || 'esp.1',
    match_status: s.match_status === 'played' || s.match_status === 'live' ? s.match_status : 'upcoming',
    real_home_score: number(s.real_home_score),
    real_away_score: number(s.real_away_score),
    match_date: text(s.match_date) || null,
    barca, rival, barca_local: s.barca_local, alineacion_estado: status(s.alineacion_estado),
    alineacion_fuente: text(s.alineacion_fuente) || null,
    arbitro_estado: s.arbitro_estado === 'confirmado' ? 'confirmado' : 'sin_confirmar',
    arbitro_nombre: text(s.arbitro_nombre) || 'Árbitro sin confirmar',
    arbitro: s.arbitro && typeof s.arbitro === 'object' ? (s.arbitro as RefereeProfile) : null,
    factor_arbitro: number(s.factor_arbitro),
    xg: { local: number(xg.local), visitante: number(xg.visitante) },
    probabilidades: { local: probability(probabilities.local), empate: probability(probabilities.empate), visitante: probability(probabilities.visitante) },
    simulaciones: number(s.simulaciones), tiempo_ejecucion: number(s.tiempo_ejecucion),
    compute_backend: text(s.compute_backend) || 'CPU (NumPy)',
    xi_impact: s.xi_impact ? { barca: parseImpact(xiRaw.barca), rival: parseImpact(xiRaw.rival) } : null,
    fuentes: array(s.fuentes).filter((v): v is string => typeof v === 'string'),
    estadisticas: Object.fromEntries(Object.entries(object(s.estadisticas)).map(([key, val]) => [key, array(val).map(parseMetric)])),
    backtest: array(s.backtest).map(parseMetric),
  }
}
export function parseSchedule(value: unknown): ScheduleData {
  const s = object(value)
  return {
    competitions: array(s.competitions) as CompetitionSummary[],
    next_match: s.next_match ? (s.next_match as ScheduleMatch) : null,
    upcoming: array(s.upcoming) as ScheduleMatch[],
    played: array(s.played) as ScheduleMatch[],
    by_competition: object(s.by_competition) as ScheduleData['by_competition'],
  }
}
export function parsePlayedMatchStats(value: unknown): PlayedMatchStats {
  const s = object(value)
  const h = object(s.home), a = object(s.away)
  return {
    event_id: text(s.event_id),
    competition_name: text(s.competition_name),
    date_iso: text(s.date_iso),
    venue: text(s.venue),
    referee: text(s.referee),
    status: text(s.status),
    home: { nombre: text(h.nombre), logo_url: text(h.logo_url), score: number(h.score) },
    away: { nombre: text(a.nombre), logo_url: text(a.logo_url), score: number(a.score) },
    stats: array(s.stats).map(v => {
      const r = object(v)
      return {
        label: text(r.label),
        home: text(r.home),
        away: text(r.away),
        home_num: number(r.home_num) ?? 0,
        away_num: number(r.away_num) ?? 0,
        is_pct: Boolean(r.is_pct),
      }
    }),
    events: array(s.events).map(v => {
      const e = object(v)
      const k = e.kind === 'goal' || e.kind === 'red' ? e.kind : 'yellow'
      return {
        minute: text(e.minute),
        type: text(e.type),
        kind: k,
        team: text(e.team),
        is_home: Boolean(e.is_home),
        text: text(e.text),
      }
    }),
  }
}
export function parseScoutAnalysis(value: unknown): ScoutAnalysisData {
  const s = object(value)
  const st = object(s.standings)
  const rk = object(s.team_rankings)
  const parseRankList = (arrRaw: unknown): TeamRankMetric[] =>
    array(arrRaw).map(x => {
      const o = object(x)
      return {
        label: text(o.label),
        avg: number(o.avg) ?? 0,
        rank: number(o.rank) ?? 0,
        total_teams: number(o.total_teams) ?? 20,
      }
    })
  const parseSide = (sideRaw: unknown) => {
    const o = object(sideRaw)
    return { attack: parseRankList(o.attack), defense: parseRankList(o.defense) }
  }
  return {
    home_team: text(s.home_team),
    away_team: text(s.away_team),
    home_logo: text(s.home_logo),
    away_logo: text(s.away_logo),
    home_history: array(s.home_history) as ScoutHistoryMatch[],
    away_history: array(s.away_history) as ScoutHistoryMatch[],
    h2h: array(s.h2h) as ScoutH2HMatch[],
    standings: {
      all: array(st.all) as StandingsRow[],
      home: array(st.home) as StandingsRow[],
      away: array(st.away) as StandingsRow[],
    },
    team_rankings: {
      home: parseSide(rk.home),
      away: parseSide(rk.away),
    },
    safe_picks: array(s.safe_picks) as SafePickItem[],
    safe_picks_disclaimer: text(s.safe_picks_disclaimer) || 'Líneas jugables en casas (Winamax/Bet365, cuota est. ≥1.15) con ≥70% de acierto real en L10/L20. Ninguna apuesta es 100% segura.',
  }
}
export interface LineupPlayerStats {
  minutes: number
  appearances: number
  starts: number
  sub_ins: number
  goals: number
  assists: number
  xg: number
  xa: number
  shots: number
  shots_on_target: number
  fouls_committed: number
  yellow_cards: number
  red_cards: number
  xg_per_90: number
  xa_per_90: number
  shots_per_90: number
  sot_per_90: number
  fouls_per_90: number
  yellow_per_90: number
  source: string
  xg_is_pure: boolean
}
export interface LineupProfilePlayer {
  id: string
  nombre: string
  short_name: string
  team_id: string
  team_name: string
  team_logo: string
  jersey: string
  posicion: string
  posicion_raw: string
  headshot_url: string | null
  es_titular: boolean
  estado: string
  motivo_baja: string
  minutos_esperados: number | null
  formation_place: number | null
  line_index: number | null
  slot_ratio: number | null
  slot_index: number | null
  stats: LineupPlayerStats
}
export interface LineupProfileTeam {
  id: string
  nombre: string
  logo_url: string
  formacion: string
  titulares: LineupProfilePlayer[]
  suplentes: LineupProfilePlayer[]
  bajas: LineupProfilePlayer[]
  plantilla: LineupProfilePlayer[]
}
export interface AnalyzeLineupData {
  competition_name: string
  alineacion_estado: LineupStatus
  alineacion_fuente: string
  barca_local: boolean
  barca: LineupProfileTeam
  rival: LineupProfileTeam
  all_players: LineupProfilePlayer[]
}
export function parseAnalyzeLineup(value: unknown): AnalyzeLineupData {
  const d = object(value)
  const parseTeamProfile = (raw: unknown): LineupProfileTeam => {
    const t = object(raw)
    const parseP = (pv: unknown): LineupProfilePlayer => {
      const p = object(pv)
      const st = object(p.stats)
      return {
        id: id(p.id),
        nombre: text(p.nombre),
        short_name: text(p.short_name) || text(p.nombre),
        team_id: text(p.team_id),
        team_name: text(p.team_name),
        team_logo: text(p.team_logo),
        jersey: text(p.jersey),
        posicion: text(p.posicion) || 'MID',
        posicion_raw: text(p.posicion_raw),
        headshot_url: text(p.headshot_url) || null,
        es_titular: Boolean(p.es_titular),
        estado: text(p.estado) || 'plantilla',
        motivo_baja: text(p.motivo_baja),
        minutos_esperados: number(p.minutos_esperados),
        formation_place: number(p.formation_place),
        line_index: number(p.line_index),
        slot_ratio: number(p.slot_ratio),
        slot_index: number(p.slot_index),
        stats: {
          minutes: number(st.minutes) ?? 0,
          appearances: number(st.appearances) ?? 0,
          starts: number(st.starts) ?? 0,
          sub_ins: number(st.sub_ins) ?? 0,
          goals: number(st.goals) ?? 0,
          assists: number(st.assists) ?? 0,
          xg: number(st.xg) ?? 0,
          xa: number(st.xa) ?? 0,
          shots: number(st.shots) ?? 0,
          shots_on_target: number(st.shots_on_target) ?? 0,
          fouls_committed: number(st.fouls_committed) ?? 0,
          yellow_cards: number(st.yellow_cards) ?? 0,
          red_cards: number(st.red_cards) ?? 0,
          xg_per_90: number(st.xg_per_90) ?? 0,
          xa_per_90: number(st.xa_per_90) ?? 0,
          shots_per_90: number(st.shots_per_90) ?? 0,
          sot_per_90: number(st.sot_per_90) ?? 0,
          fouls_per_90: number(st.fouls_per_90) ?? 0,
          yellow_per_90: number(st.yellow_per_90) ?? 0,
          source: text(st.source) || 'sin_datos',
          xg_is_pure: Boolean(st.xg_is_pure),
        },
      }
    }
    return {
      id: id(t.id),
      nombre: text(t.nombre),
      logo_url: text(t.logo_url),
      formacion: text(t.formacion),
      titulares: array(t.titulares).map(parseP),
      suplentes: array(t.suplentes).map(parseP),
      bajas: array(t.bajas).map(parseP),
      plantilla: array(t.plantilla).map(parseP),
    }
  }
  const barca = parseTeamProfile(d.barca)
  const rival = parseTeamProfile(d.rival)
  return {
    competition_name: text(d.competition_name) || 'LaLiga',
    alineacion_estado: status(d.alineacion_estado),
    alineacion_fuente: text(d.alineacion_fuente),
    barca_local: Boolean(d.barca_local),
    barca,
    rival,
    all_players: [...barca.plantilla, ...rival.plantilla],
  }
}
export interface BookmakerOddsBlock {
  label: string
  status: 'connected' | 'missing_key' | 'not_found' | 'unsupported' | 'error'
  reason: string
  odds: Record<string, number>
}
export interface LiveOddsData {
  status: 'connected' | 'missing_key' | 'not_found' | 'error'
  provider: string
  message: string
  updated_at: string
  fetched_at: string
  from_cache: boolean
  credits_remaining: number | null
  credits_used: number | null
  home_team: string
  away_team: string
  winamax: BookmakerOddsBlock
  pokerstars: BookmakerOddsBlock
}
export function parseLiveOdds(value: unknown): LiveOddsData {
  const o = object(value)
  const parseBlock = (raw: unknown, fallbackLabel: string): BookmakerOddsBlock => {
    const b = object(raw)
    const rawOdds = object(b.odds)
    const odds: Record<string, number> = {}
    for (const [k, v] of Object.entries(rawOdds)) {
      const n = number(v)
      if (n != null && n > 1) odds[k] = n
    }
    const st = text(b.status)
    const validStatus = (['connected', 'missing_key', 'not_found', 'unsupported', 'error'] as const).includes(st as any)
      ? (st as BookmakerOddsBlock['status'])
      : 'error'
    return {
      label: text(b.label) || fallbackLabel,
      status: validStatus,
      reason: text(b.reason),
      odds,
    }
  }
  const st = text(o.status)
  const validStatus = (['connected', 'missing_key', 'not_found', 'error'] as const).includes(st as any)
    ? (st as LiveOddsData['status'])
    : 'error'
  return {
    status: validStatus,
    provider: text(o.provider),
    message: text(o.message),
    updated_at: text(o.updated_at),
    fetched_at: text(o.fetched_at),
    from_cache: Boolean(o.from_cache),
    credits_remaining: number(o.credits_remaining),
    credits_used: number(o.credits_used),
    home_team: text(o.home_team),
    away_team: text(o.away_team),
    winamax: parseBlock(o.winamax, 'Winamax'),
    pokerstars: parseBlock(o.pokerstars, 'PokerStars'),
  }
}
export interface PlayerMatchLog {
  event_id: string
  date: string
  date_iso: string
  opponent: string
  opponent_logo: string
  competition: string
  is_home: boolean
  score: string
  starter: boolean
  goals: number
  assists: number
  goal_or_assist: number
  shots: number
  shots_on_target: number
  fouls_committed: number
  fouls_suffered: number
  offsides: number
  yellow_cards: number
  red_cards: number
  saves: number
  goals_conceded: number
  clean_sheet: number
}
export interface PlayerAnalysisData {
  team_name: string
  player_name: string
  athlete_id: string
  matches_scanned: number
  matches_count: number
  logs: PlayerMatchLog[]
}
export function parsePlayerAnalysis(value: unknown): PlayerAnalysisData {
  const d = object(value)
  return {
    team_name: text(d.team_name),
    player_name: text(d.player_name),
    athlete_id: text(d.athlete_id),
    matches_scanned: number(d.matches_scanned) ?? 0,
    matches_count: number(d.matches_count) ?? 0,
    logs: array(d.logs) as PlayerMatchLog[],
  }
}
export async function requestApi(base: string, path: string, body?: unknown): Promise<unknown> {
  const response = await fetch(`${base.replace(/\/+$/, '')}${path}`, {
    method: body === undefined ? 'GET' : 'POST',
    headers: { Accept: 'application/json', ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    signal: AbortSignal.timeout(body === undefined ? (path.startsWith('/api/lineup') ? 45000 : 30000) : 180000),
  })
  if (!response.ok) throw new Error(`La API respondió HTTP ${response.status} en ${path}.`)
  if (!response.headers.get('content-type')?.includes('application/json')) throw new Error(`${path} no devuelve JSON. Comprueba la dirección del backend.`)
  return response.json()
}
