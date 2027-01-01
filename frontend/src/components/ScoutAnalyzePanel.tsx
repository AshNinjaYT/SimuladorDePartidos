import { useMemo, useState } from 'react'
import type { SafePickItem, ScoutAnalysisData, ScoutHistoryMatch, Simulation } from '../api'

export type PickStatus = 'pending' | 'won' | 'lost'

export type SavedPick = {
  id: string
  matchTitle: string
  marketKey: string
  marketLabel: string
  selectionLabel?: string
  direction: 'over' | 'under'
  line: number
  hitRatePct: number
  hits: number
  total: number
  mcProb: number | null
  mcOdds: number | null
  status?: PickStatus
  createdAt: string
}

type OutcomeOpt = { code: string; label: string }

type MarketDef = {
  key: string
  label: string
  unit: string
  kind: 'numeric' | 'binary' | 'outcome'
  defaultLine: number
  lines: number[]
  teamLines?: number[]
  outcomes?: OutcomeOpt[]
  supportsPeriod?: boolean
}

const SCOUT_MARKETS: MarketDef[] = [
  { key: 'goals', label: 'Goles', unit: 'goles', kind: 'numeric', defaultLine: 2.5, lines: [1.5, 2.5, 3.5, 4.5, 5.5], teamLines: [0.5, 1.5, 2.5, 3.5], supportsPeriod: true },
  { key: 'goals_1h', label: 'Goles 1ª parte', unit: 'goles 1ª parte', kind: 'numeric', defaultLine: 0.5, lines: [0.5, 1.5, 2.5], teamLines: [0.5, 1.5] },
  { key: 'goals_2h', label: 'Goles 2ª parte', unit: 'goles 2ª parte', kind: 'numeric', defaultLine: 1.5, lines: [0.5, 1.5, 2.5, 3.5], teamLines: [0.5, 1.5, 2.5] },
  {
    key: 'highest_half',
    label: 'Mitad con más goles',
    unit: 'goles',
    kind: 'outcome',
    defaultLine: 0.5,
    lines: [0.5],
    outcomes: [
      { code: '1H', label: 'Más goles en 1ª parte' },
      { code: 'EQ', label: 'Mismos goles en ambas' },
      { code: '2H', label: 'Más goles en 2ª parte' },
    ],
  },
  {
    key: 'result',
    label: 'Resultado',
    unit: 'pts',
    kind: 'outcome',
    defaultLine: 0.5,
    lines: [0.5],
    outcomes: [
      { code: 'W', label: 'Victoria' },
      { code: 'D', label: 'Empate' },
      { code: 'L', label: 'Derrota' },
      { code: 'WD', label: 'No pierde (1X / X2)' },
    ],
  },
  { key: 'clean_sheet', label: 'Portería a cero', unit: 'goles', kind: 'binary', defaultLine: 0.5, lines: [0.5] },
  { key: 'goals_against', label: 'Goles encajados', unit: 'goles', kind: 'numeric', defaultLine: 1.5, lines: [0.5, 1.5, 2.5, 3.5], teamLines: [0.5, 1.5, 2.5, 3.5] },
  { key: 'corners', label: 'Corners', unit: 'corners', kind: 'numeric', defaultLine: 9.5, lines: [7.5, 8.5, 9.5, 10.5, 11.5, 12.5, 13.5], teamLines: [3.5, 4.5, 5.5, 6.5, 7.5, 8.5] },
  { key: 'cards', label: 'Tarjetas', unit: 'tarjetas', kind: 'numeric', defaultLine: 4.5, lines: [2.5, 3.5, 4.5, 5.5, 6.5, 7.5], teamLines: [1.5, 2.5, 3.5, 4.5] },
  { key: 'reds', label: 'Tarjetas rojas', unit: 'rojas', kind: 'numeric', defaultLine: 0.5, lines: [0.5, 1.5], teamLines: [0.5, 1.5] },
  { key: 'shots', label: 'Tiros', unit: 'tiros', kind: 'numeric', defaultLine: 23.5, lines: [21.5, 22.5, 23.5, 24.5, 25.5, 26.5, 27.5, 29.5, 31.5], teamLines: [9.5, 10.5, 11.5, 12.5, 13.5, 14.5, 15.5, 17.5] },
  { key: 'sot', label: 'Tiros a puerta', unit: 'tiros a puerta', kind: 'numeric', defaultLine: 8.5, lines: [6.5, 7.5, 8.5, 9.5, 10.5, 11.5, 12.5], teamLines: [3.5, 4.5, 5.5, 6.5, 7.5] },
  { key: 'fouls', label: 'Faltas', unit: 'faltas', kind: 'numeric', defaultLine: 22.5, lines: [19.5, 20.5, 21.5, 22.5, 24.5, 26.5, 28.5, 30.5], teamLines: [8.5, 9.5, 10.5, 11.5, 12.5, 13.5, 14.5] },
  { key: 'btts', label: 'Ambos Equipos Marcan', unit: 'goles', kind: 'binary', defaultLine: 0.5, lines: [0.5] },
  { key: 'cards_both', label: 'Tarjetas para ambos equipos', unit: 'tarjetas', kind: 'binary', defaultLine: 0.5, lines: [0.5] },
]

function availableLines(def: MarketDef, scope: 'both' | 'home' | 'away'): number[] {
  if (scope !== 'both' && def.teamLines && def.teamLines.length) return def.teamLines
  return def.lines
}

function snapLine(lines: number[], target: number): number {
  if (lines.includes(target)) return target
  return lines.reduce((best, curr) => Math.abs(curr - target) < Math.abs(best - target) ? curr : best, lines[0])
}

function extractStatPair(
  m: ScoutHistoryMatch,
  key: string,
  scope: 'both' | 'home' | 'away',
  period: 'full' | 'ht' | '2h',
  outcome: string = '2H',
): { team: number; opp: number; boolHit?: boolean } {
  if (key === 'goals') {
    const t = period === 'ht' ? m.ht_goals_for : period === '2h' ? m.h2_goals_for : m.goals_for
    const o = period === 'ht' ? m.ht_goals_against : period === '2h' ? m.h2_goals_against : m.goals_against
    return scope === 'both' ? { team: t, opp: o } : { team: t, opp: 0 }
  }
  if (key === 'goals_1h') return scope === 'both' ? { team: m.ht_goals_for, opp: m.ht_goals_against } : { team: m.ht_goals_for, opp: 0 }
  if (key === 'goals_2h') return scope === 'both' ? { team: m.h2_goals_for, opp: m.h2_goals_against } : { team: m.h2_goals_for, opp: 0 }
  if (key === 'goals_against') return { team: m.goals_against, opp: 0 }
  if (key === 'highest_half') {
    const h1 = scope === 'both' ? m.ht_goals_for + m.ht_goals_against : m.ht_goals_for
    const h2 = scope === 'both' ? m.h2_goals_for + m.h2_goals_against : m.h2_goals_for
    const hit = outcome === '1H' ? h1 > h2 : outcome === 'EQ' ? h1 === h2 : h2 > h1
    return { team: h1, opp: h2, boolHit: hit }
  }
  if (key === 'result') {
    const res = m.result
    const hit = outcome === 'W' ? res === 'W' : outcome === 'D' ? res === 'D' : outcome === 'L' ? res === 'L' : (res === 'W' || res === 'D')
    return { team: m.goals_for, opp: m.goals_against, boolHit: hit }
  }
  if (key === 'clean_sheet') {
    return { team: m.goals_against, opp: 0, boolHit: m.goals_against === 0 }
  }
  if (key === 'corners') return scope === 'both' ? { team: m.corners_for, opp: m.corners_against } : { team: m.corners_for, opp: 0 }
  if (key === 'cards') return scope === 'both' ? { team: m.cards_for, opp: m.cards_against } : { team: m.cards_for, opp: 0 }
  if (key === 'reds') return scope === 'both' ? { team: m.reds_for, opp: m.reds_against } : { team: m.reds_for, opp: 0 }
  if (key === 'shots') return scope === 'both' ? { team: m.shots_for, opp: m.shots_against } : { team: m.shots_for, opp: 0 }
  if (key === 'sot') return scope === 'both' ? { team: m.sot_for, opp: m.sot_against } : { team: m.sot_for, opp: 0 }
  if (key === 'fouls') return scope === 'both' ? { team: m.fouls_for, opp: m.fouls_against } : { team: m.fouls_for, opp: 0 }
  if (key === 'btts') {
    return { team: m.goals_for, opp: m.goals_against, boolHit: m.goals_for >= 1 && m.goals_against >= 1 }
  }
  if (key === 'cards_both') {
    return { team: m.cards_for, opp: m.cards_against, boolHit: m.cards_for >= 1 && m.cards_against >= 1 }
  }
  return { team: 0, opp: 0 }
}

function buildSelectionLabel(
  def: MarketDef,
  direction: 'over' | 'under',
  line: number,
  outcome: string,
): string {
  if (def.kind === 'binary') return `${def.label} · ${direction === 'over' ? 'Sí' : 'No'}`
  if (def.kind === 'outcome') {
    const found = def.outcomes?.find(o => o.code === outcome)
    return found ? found.label : def.label
  }
  return `${direction === 'over' ? 'Más de' : 'Menos de'} ${line} ${def.unit}`
}

function findMcMetricForScoutPick(
  sim: Simulation | null,
  marketKey: string,
  direction: 'over' | 'under',
  line: number,
  scope: 'both' | 'home' | 'away',
  period: 'full' | 'ht' | '2h',
) {
  if (!sim) return null
  const allMetrics = Object.values(sim.estadisticas || {}).flat()
  const sign = direction === 'over' ? '+' : '-'
  const prefix = scope === 'both' ? '' : 'Barça '
  if (marketKey === 'btts') {
    const hit = allMetrics.find(m => m.titulo === 'Ambos Marcan (BTTS)')
    if (!hit || hit.probabilidad == null) return null
    if (direction === 'over') return hit
    const p = Math.max(0, 100 - hit.probabilidad)
    return { titulo: 'BTTS No', probabilidad: p, cuota: p > 0 ? +(100 / p).toFixed(2) : null, media: null }
  }
  if (marketKey === 'reds') {
    const hit = allMetrics.find(m => m.titulo === 'Habrá Tarjeta Roja (+0.5)')
    return direction === 'over' && line === 0.5 && hit ? hit : null
  }
  const candidates: string[] = []
  if (marketKey === 'goals_1h') candidates.push(`1a Mitad ${sign}${line} Goles`, `1ª Mitad ${sign}${line} Goles`)
  else if (marketKey === 'goals_2h') candidates.push(`2ª Mitad ${sign}${line} Goles`)
  else if (marketKey === 'goals') {
    if (period === 'ht') candidates.push(`1a Mitad ${sign}${line} Goles`, `1ª Mitad ${sign}${line} Goles`)
    else if (period === '2h') candidates.push(`2ª Mitad ${sign}${line} Goles`)
    else if (scope === 'both') candidates.push(`${sign}${line} Goles Totales`)
    else candidates.push(`${prefix}${sign}${line} Goles`)
  } else if (marketKey === 'corners') {
    if (period === 'ht') candidates.push(`1ª Mitad ${sign}${line} Córners`)
    else if (scope === 'both') candidates.push(`${sign}${line} Córners Totales`)
    else candidates.push(`${prefix}${sign}${line} Córners`)
  } else if (marketKey === 'cards') {
    if (scope === 'both') candidates.push(`${sign}${line} Tarjetas Totales`)
    else candidates.push(`${prefix}${sign}${line} Tarjetas`)
  } else if (marketKey === 'shots') {
    if (scope === 'both') candidates.push(`${sign}${line} Tiros Totales`)
    else candidates.push(`${prefix}${sign}${line} Tiros`)
  } else if (marketKey === 'sot') {
    if (scope === 'both') candidates.push(`${sign}${line} Tiros a Puerta Totales`)
    else candidates.push(`${prefix}${sign}${line} Tiros a Puerta`)
  } else if (marketKey === 'fouls') {
    const faltasMetrics = sim.estadisticas['Faltas'] || []
    const word = direction === 'over' ? 'Más de' : 'Menos de'
    const label = scope === 'both' ? `${word} ${line} Faltas Totales` : `Barça ${word} ${line} Faltas`
    const found = faltasMetrics.find(m => m.titulo === label)
    if (found) return found
  }
  for (const title of candidates) {
    const found = allMetrics.find(m => m.titulo === title)
    if (found && found.probabilidad != null) return found
  }
  return null
}

function TeamCrest({ src, name }: { src?: string; name: string }) {
  const [failed, setFailed] = useState(false)
  if (src && !failed) {
    return <img src={src} alt={name} className="sp-crest-img" onError={() => setFailed(true)} />
  }
  const letters = name.split(/\s+/).filter(Boolean).map(w => w[0]).join('').slice(0, 3).toUpperCase()
  return <span className="sp-crest-fallback">{letters || 'FC'}</span>
}

function BarColumn({
  match,
  teamVal,
  oppVal,
  hit,
  maxScale,
  teamName,
  showOppStack,
  isBoolean,
}: {
  match: ScoutHistoryMatch
  teamVal: number
  oppVal: number
  hit: boolean
  maxScale: number
  teamName: string
  showOppStack: boolean
  isBoolean: boolean
}) {
  const total = isBoolean ? 1 : teamVal + (showOppStack ? oppVal : 0)
  const labelText = isBoolean ? (hit ? 'Sí' : 'No') : String(total)
  const totalPct = isBoolean ? (hit ? 82 : 34) : Math.min(100, (total / Math.max(1, maxScale)) * 100)
  const teamSharePct = isBoolean ? 100 : (total > 0 ? (teamVal / total) * 100 : 100)
  const oppSharePct = isBoolean ? 0 : (total > 0 && showOppStack ? (oppVal / total) * 100 : 0)
  const tip = showOppStack && !isBoolean
    ? `${match.date} · ${match.is_home ? 'vs' : '@'} ${match.opponent} · ${teamName}: ${teamVal} + ${oppVal} = ${total}`
    : `${match.date} · ${match.is_home ? 'vs' : '@'} ${match.opponent} · ${teamVal}-${oppVal} (${labelText})`

  return (
    <div className="sp-bar-col" title={tip}>
      <div className="sp-bar-track">
        <div className="sp-bar-val">{labelText}</div>
        <div className="sp-bar-stack" style={{ height: `${Math.max(4, totalPct)}%` }}>
          {showOppStack && oppSharePct > 0 && (
            <div className={`sp-bar-seg opp ${hit ? 'hit' : 'miss'}`} style={{ height: `${oppSharePct}%` }} />
          )}
          <div className={`sp-bar-seg team ${hit ? 'hit' : 'miss'}`} style={{ height: `${teamSharePct}%` }} />
        </div>
      </div>
      <div className="sp-bar-axis">
        <div className="sp-bar-opp-crest">
          <TeamCrest src={match.opponent_logo} name={match.opponent} />
        </div>
        <span className={`sp-ha-dot ${match.is_home ? 'home' : 'away'}`}>{match.is_home ? 'L' : 'V'}</span>
        <span className="sp-bar-date">{match.date}</span>
      </div>
    </div>
  )
}

export function ScoutAnalyzePanel({
  scout,
  simData,
  loading,
  onSavePick,
}: {
  scout: ScoutAnalysisData | null
  simData: Simulation | null
  loading: boolean
  onSavePick: (pick: SavedPick) => void
}) {
  const [marketKey, setMarketKey] = useState<string>('shots')
  const [direction, setDirection] = useState<'over' | 'under'>('over')
  const [line, setLine] = useState<number>(23.5)
  const [outcome, setOutcome] = useState<string>('2H')
  const [scope, setScope] = useState<'both' | 'home' | 'away'>('both')
  const [sample, setSample] = useState<'L5' | 'L10' | 'L20' | 'H2H'>('L10')
  const [venueFilter, setVenueFilter] = useState<'all' | 'match_venue'>('all')
  const [rivalTier, setRivalTier] = useState<'all' | 'top6' | 'mid' | 'bottom'>('all')
  const [period, setPeriod] = useState<'full' | 'ht' | '2h'>('full')
  const [safeTab, setSafeTab] = useState<'all' | 'match' | 'team' | 'player'>('all')

  const activeMarket = SCOUT_MARKETS.find(m => m.key === marketKey) || SCOUT_MARKETS[0]
  const currentLines = availableLines(activeMarket, scope)
  const isNonNumeric = activeMarket.kind !== 'numeric'

  const selectMarket = (m: MarketDef, nextScope: 'both' | 'home' | 'away' = scope) => {
    setMarketKey(m.key)
    const lines = availableLines(m, nextScope)
    setLine(snapLine(lines, m.defaultLine))
    if (m.outcomes?.length) setOutcome(m.outcomes[m.outcomes.length - 1].code)
    if (!m.supportsPeriod) setPeriod('full')
  }

  const handleScopeChange = (nextScope: 'both' | 'home' | 'away') => {
    setScope(nextScope)
    const lines = availableLines(activeMarket, nextScope)
    setLine(prev => snapLine(lines, prev))
  }

  // Standings rank map for "Nivel del rival" filter
  const rankMap = useMemo(() => {
    const map: Record<string, number> = {}
    for (const row of scout?.standings.all || []) {
      map[row.team.toLowerCase()] = row.rank
    }
    return map
  }, [scout])

  const matchesTier = (m: ScoutHistoryMatch): boolean => {
    if (rivalTier === 'all') return true
    const rank = rankMap[m.opponent.toLowerCase()]
    if (!rank) return false
    if (rivalTier === 'top6') return rank <= 6
    if (rivalTier === 'mid') return rank >= 7 && rank <= 14
    return rank >= 15
  }

  const evalList = useMemo(() => {
    if (!scout) return { homeRows: [] as ScoutHistoryMatch[], awayRows: [] as ScoutHistoryMatch[], h2hRows: [] as ScoutHistoryMatch[] }
    const filterVenue = (list: ScoutHistoryMatch[], expectHome: boolean) =>
      venueFilter === 'match_venue' ? list.filter(x => x.is_home === expectHome) : list
    const sliceN = (list: ScoutHistoryMatch[], n: number) => list.slice(-n)
    const nLimit = sample === 'L5' ? 5 : sample === 'L20' ? 20 : 10
    return {
      homeRows: sample === 'H2H' ? scout.h2h : sliceN(filterVenue(scout.home_history, true).filter(matchesTier), nLimit),
      awayRows: sample === 'H2H' ? [] : sliceN(filterVenue(scout.away_history, false).filter(matchesTier), nLimit),
      h2hRows: scout.h2h,
    }
  }, [scout, sample, venueFilter, rivalTier, rankMap])

  const computeHit = (
    m: ScoutHistoryMatch,
    curLine: number,
    curDir: 'over' | 'under',
    curKey: string,
    curScope: 'both' | 'home' | 'away',
    curPeriod: 'full' | 'ht' | '2h',
    curOutcome: string,
  ) => {
    const pair = extractStatPair(m, curKey, curScope, curPeriod, curOutcome)
    const total = pair.team + (curScope === 'both' ? pair.opp : 0)
    let hit: boolean
    if (pair.boolHit !== undefined) {
      hit = curDir === 'over' ? pair.boolHit : !pair.boolHit
    } else {
      hit = curDir === 'over' ? total > curLine : total < curLine
    }
    return { ...pair, total, hit }
  }

  const homeEvaluated = evalList.homeRows.map(m => ({ match: m, ...computeHit(m, line, direction, marketKey, scope, period, outcome) }))
  const awayEvaluated = evalList.awayRows.map(m => ({ match: m, ...computeHit(m, line, direction, marketKey, scope, period, outcome) }))

  const combinedRows = useMemo(() => {
    if (sample === 'H2H') return homeEvaluated
    if (scope === 'home') return homeEvaluated
    if (scope === 'away') return awayEvaluated
    return [...homeEvaluated, ...awayEvaluated]
  }, [sample, scope, homeEvaluated, awayEvaluated])

  const totalHits = combinedRows.filter(r => r.hit).length
  const totalCount = combinedRows.length
  const hitRatePct = totalCount > 0 ? Math.round((totalHits / totalCount) * 100) : 0

  const maxChartVal = useMemo(() => {
    if (isNonNumeric) return 1
    const maxData = combinedRows.reduce((acc, r) => Math.max(acc, r.total), 0)
    return Math.max(maxData + 2, Math.ceil(line) + 2, 4)
  }, [combinedRows, line, isNonNumeric])

  const lineBottomPct = isNonNumeric ? 50 : Math.min(96, Math.max(4, (line / maxChartVal) * 100))

  // L5 / L10 / L20 / H2H quick summary percentages
  const samplePcts = useMemo(() => {
    if (!scout) return { L5: 0, L10: 0, L20: 0, H2H: 0 }
    const rateFor = (rows: ScoutHistoryMatch[]) => {
      if (!rows.length) return 0
      const hits = rows.filter(m => computeHit(m, line, direction, marketKey, scope, period, outcome).hit).length
      return Math.round((hits / rows.length) * 100)
    }
    const baseHome = (venueFilter === 'match_venue' ? scout.home_history.filter(x => x.is_home) : scout.home_history).filter(matchesTier)
    const baseAway = (venueFilter === 'match_venue' ? scout.away_history.filter(x => !x.is_home) : scout.away_history).filter(matchesTier)
    const joinSample = (n: number) => scope === 'home' ? baseHome.slice(-n) : scope === 'away' ? baseAway.slice(-n) : [...baseHome.slice(-n), ...baseAway.slice(-n)]
    return {
      L5: rateFor(joinSample(5)),
      L10: rateFor(joinSample(10)),
      L20: rateFor(joinSample(20)),
      H2H: rateFor(scout.h2h),
    }
  }, [scout, line, direction, marketKey, scope, period, venueFilter, outcome, rivalTier, rankMap])

  // Player Safe Picks derived directly from Monte Carlo simulation when available
  const playerSafePicks: SafePickItem[] = useMemo(() => {
    if (!simData) return []
    const out: SafePickItem[] = []
    const candidateKeys = ['+0.5 Tiros Puerta', '+1.5 Tiros', '+0.5 Faltas', 'Gol o Asistencia', '+0.5 Gol']
    for (const team of [simData.barca, simData.rival]) {
      for (const p of team.titulares) {
        if (p.posicion === 'GK') continue
        for (const mk of candidateKeys) {
          const m = p.mercados[mk]
          if (!m || m.probabilidad == null || m.cuota == null) continue
          if (m.probabilidad >= 70 && m.cuota >= 1.15) {
            out.push({
              id: `player:${team.id}:${p.id}:${mk}`,
              entity_type: 'player',
              entity_name: `${p.nombre_corto} (${team.nombre})`,
              market_key: 'sot',
              market_label: mk,
              selection_label: `${p.nombre_corto} · ${mk}`,
              direction: 'over',
              line: mk.includes('1.5') ? 1.5 : 0.5,
              scope: team.id === simData.barca.id ? (simData.barca_local ? 'home' : 'away') : (simData.barca_local ? 'away' : 'home'),
              hit_rate: Math.round(m.probabilidad),
              hits: 0,
              total: 0,
              l5_rate: Math.round(m.probabilidad),
              l10_rate: Math.round(m.probabilidad),
              l20_rate: Math.round(m.probabilidad),
              est_odds: +m.cuota.toFixed(2),
              confidence_tier: m.probabilidad >= 82 ? 'muy_alta' : 'alta',
              mc_prob: m.probabilidad,
              mc_odds: m.cuota,
            })
          }
        }
      }
    }
    return out.sort((a, b) => b.hit_rate - a.hit_rate).slice(0, 6)
  }, [simData])

  const allSafePicks: SafePickItem[] = useMemo(() => {
    const base = (scout?.safe_picks || []).map(sp => {
      const mc = findMcMetricForScoutPick(simData, sp.market_key, sp.direction, sp.line, sp.scope, 'full')
      return { ...sp, mc_prob: mc?.probabilidad ?? null, mc_odds: mc?.cuota ?? null }
    })
    return [...base, ...playerSafePicks]
  }, [scout, simData, playerSafePicks])

  const safeCounts = useMemo(() => ({
    all: allSafePicks.length,
    match: allSafePicks.filter(p => p.entity_type === 'match').length,
    team: allSafePicks.filter(p => p.entity_type === 'team').length,
    player: allSafePicks.filter(p => p.entity_type === 'player').length,
  }), [allSafePicks])

  const visibleSafePicks = safeTab === 'all' ? allSafePicks : allSafePicks.filter(p => p.entity_type === safeTab)

  const featuredInsights = useMemo(() => {
    if (!scout) return []
    const checks: Array<{ key: string; label: string; dir: 'over' | 'under'; line: number }> = [
      { key: 'goals', label: 'Goles totales · Más de 1.5', dir: 'over', line: 1.5 },
      { key: 'goals', label: 'Goles totales · Más de 2.5', dir: 'over', line: 2.5 },
      { key: 'goals_2h', label: 'Goles 2ª parte · Más de 0.5', dir: 'over', line: 0.5 },
      { key: 'btts', label: 'Ambos Equipos Marcan · Sí', dir: 'over', line: 0.5 },
      { key: 'corners', label: 'Corners totales · Más de 8.5', dir: 'over', line: 8.5 },
      { key: 'shots', label: 'Tiros totales · Más de 22.5', dir: 'over', line: 22.5 },
      { key: 'sot', label: 'Tiros a puerta · Más de 7.5', dir: 'over', line: 7.5 },
      { key: 'cards', label: 'Tarjetas totales · Más de 3.5', dir: 'over', line: 3.5 },
      { key: 'fouls', label: 'Faltas totales · Más de 20.5', dir: 'over', line: 20.5 },
    ]
    const last10 = [...scout.home_history.slice(-10), ...scout.away_history.slice(-10)]
    return checks
      .map(ch => {
        const hits = last10.filter(m => computeHit(m, ch.line, ch.dir, ch.key, 'both', 'full', '2H').hit).length
        const pct = last10.length ? Math.round((hits / last10.length) * 100) : 0
        const mc = findMcMetricForScoutPick(simData, ch.key, ch.dir, ch.line, 'both', 'full')
        return { ...ch, hits, total: last10.length, pct, mcProb: mc?.probabilidad ?? null, mcOdds: mc?.cuota ?? null }
      })
      .sort((a, b) => (b.pct + (b.mcProb ?? 0) * 0.4) - (a.pct + (a.mcProb ?? 0) * 0.4))
      .slice(0, 5)
  }, [scout, simData])

  const avgSummaryRows = useMemo(() => {
    if (!scout) return []
    const calc = (list: ScoutHistoryMatch[]) => {
      if (!list.length) return { forAvg: 0, againstAvg: 0, totalAvg: 0 }
      let f = 0, a = 0
      for (const m of list) {
        const p = extractStatPair(m, marketKey, 'both', period, outcome)
        f += p.team
        a += p.opp
      }
      return { forAvg: f / list.length, againstAvg: a / list.length, totalAvg: (f + a) / list.length }
    }
    const hAll = calc(scout.home_history.slice(-10))
    const hLoc = calc(scout.home_history.filter(m => m.is_home).slice(-10))
    const aAll = calc(scout.away_history.slice(-10))
    const aVis = calc(scout.away_history.filter(m => !m.is_home).slice(-10))
    return [
      { team: scout.home_team, logo: scout.home_logo, tag: 'Todos', ...hAll },
      { team: scout.home_team, logo: scout.home_logo, tag: 'En casa', ...hLoc },
      { team: scout.away_team, logo: scout.away_logo, tag: 'Todos', ...aAll },
      { team: scout.away_team, logo: scout.away_logo, tag: 'Fuera', ...aVis },
    ]
  }, [scout, marketKey, period, outcome])

  const mcMatch = findMcMetricForScoutPick(simData, marketKey, direction, line, scope, period)
  const showHomeChart = sample === 'H2H' || scope === 'both' || scope === 'home'
  const showAwayChart = sample !== 'H2H' && (scope === 'both' || scope === 'away')
  const selectionLabel = buildSelectionLabel(activeMarket, direction, line, outcome)
  const scopeLabel = scope === 'home' ? ` (${scout?.home_team || 'Local'})` : scope === 'away' ? ` (${scout?.away_team || 'Visitante'})` : ''
  const headerTitle = `${activeMarket.label}${scopeLabel} · ${selectionLabel}`

  const handleSave = () => {
    if (!scout) return
    onSavePick({
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      matchTitle: `${scout.home_team} vs ${scout.away_team}`,
      marketKey,
      marketLabel: activeMarket.label,
      selectionLabel,
      direction,
      line,
      hitRatePct,
      hits: totalHits,
      total: totalCount,
      mcProb: mcMatch?.probabilidad ?? null,
      mcOdds: mcMatch?.cuota ?? null,
      status: 'pending',
      createdAt: new Date().toLocaleTimeString('es-ES', { hour: '2-digit', minute: '2-digit' }),
    })
  }

  const jumpToSafePick = (sp: SafePickItem) => {
    const def = SCOUT_MARKETS.find(m => m.key === sp.market_key)
    if (!def) return
    setScope(sp.scope)
    setMarketKey(def.key)
    const lines = availableLines(def, sp.scope)
    setLine(snapLine(lines, sp.line))
    setDirection(sp.direction)
    if (sp.outcome) setOutcome(sp.outcome)
    if (!def.supportsPeriod) setPeriod('full')
  }

  return (
    <div className="sp-analyze-wrap">
      {/* Safe Picks Panel (Winamax minimums, >=70% hit rate, >=1.15 odds) */}
      {(allSafePicks.length > 0 || !loading) && (
        <section className="sp-card sp-safe-panel">
          <div className="sp-safe-head">
            <div>
              <h3>Apuestas &ldquo;seguras&rdquo; · Alta probabilidad <span className="sp-safe-badge">{safeCounts.all} opciones ≥1.15</span></h3>
              <p>{scout?.safe_picks_disclaimer || 'Líneas jugables en casas (Winamax/Bet365, cuota est. ≥1.15) con ≥70% de acierto real en L10/L20. Ninguna apuesta es 100% segura.'}</p>
            </div>
            <div className="sp-lu-toggle">
              {([
                ['all', `Todos (${safeCounts.all})`],
                ['match', `Partido (${safeCounts.match})`],
                ['team', `Equipos (${safeCounts.team})`],
                ['player', `Jugadores (${safeCounts.player})`],
              ] as const).map(([id, lbl]) => (
                <button key={id} type="button" className={safeTab === id ? 'active' : ''} onClick={() => setSafeTab(id)}>
                  {lbl}
                </button>
              ))}
            </div>
          </div>

          {visibleSafePicks.length === 0 ? (
            <p className="sp-muted-note">
              {safeTab === 'player' && !simData
                ? 'Ejecuta una simulación en el modo Simular para ver líneas jugables de jugadores (≥70% y cuota ≥1.15).'
                : 'No hay líneas jugables (cuota ≥1.15 y acierto ≥70%) en esta categoría para este partido.'}
            </p>
          ) : (
            <div className="sp-safe-grid">
              {visibleSafePicks.map(sp => {
                const entityTag = sp.entity_type === 'player' ? 'Jugador' : sp.entity_type === 'team' ? 'Equipo' : 'Partido'
                return (
                  <article key={sp.id} className={`sp-safe-card ${sp.confidence_tier === 'muy_alta' ? 'is-high' : ''}`}>
                    <div className="sp-safe-card-top">
                      <span className={`sp-safe-entity is-${sp.entity_type}`}>{entityTag}</span>
                      <span className="sp-safe-odds">Est. @{sp.est_odds.toFixed(2)}</span>
                    </div>
                    <strong>{sp.selection_label}</strong>
                    <div className="sp-safe-metrics">
                      <b className={sp.hit_rate >= 82 ? 'txt-green' : 'txt-amber'}>{sp.hit_rate}%</b>
                      {sp.entity_type === 'player' ? (
                        <small>Monte Carlo {sp.mc_prob?.toFixed(1)}%</small>
                      ) : (
                        <small>L5 {sp.l5_rate}% · L10 {sp.l10_rate}% · L20 {sp.l20_rate}%</small>
                      )}
                    </div>
                    {sp.entity_type !== 'player' && sp.mc_prob != null && (
                      <small className="sp-safe-mc">MC: {sp.mc_prob.toFixed(1)}% {sp.mc_odds != null ? `(@${sp.mc_odds.toFixed(2)})` : ''}</small>
                    )}
                    <div className="sp-safe-actions">
                      {sp.entity_type !== 'player' && (
                        <button type="button" className="button secondary" onClick={() => jumpToSafePick(sp)}>Ver gráfica</button>
                      )}
                      <button
                        type="button"
                        className="button secondary"
                        onClick={() => onSavePick({
                          id: `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
                          matchTitle: scout ? `${scout.home_team} vs ${scout.away_team}` : sp.entity_name,
                          marketKey: sp.market_key,
                          marketLabel: sp.market_label,
                          selectionLabel: sp.selection_label,
                          direction: sp.direction,
                          line: sp.line,
                          hitRatePct: sp.hit_rate,
                          hits: sp.hits,
                          total: sp.total,
                          mcProb: sp.mc_prob ?? null,
                          mcOdds: sp.mc_odds ?? null,
                          status: 'pending',
                          createdAt: new Date().toLocaleTimeString('es-ES', { hour: '2-digit', minute: '2-digit' }),
                        })}
                      >
                        Guardar
                      </button>
                    </div>
                  </article>
                )
              })}
            </div>
          )}
        </section>
      )}

      {/* Top Filter Bar matching Scout Picks */}
      <div className="sp-filter-row">
        <label className="sp-filter-pill">
          <span>Ámbito</span>
          <select value={scope} onChange={e => handleScopeChange(e.target.value as 'both' | 'home' | 'away')}>
            <option value="both">Ambos equipos</option>
            <option value="home">{scout?.home_team || 'Local'}</option>
            <option value="away">{scout?.away_team || 'Visitante'}</option>
          </select>
        </label>
        <label className="sp-filter-pill is-lime">
          <span>Muestra</span>
          <select value={sample} onChange={e => setSample(e.target.value as 'L5' | 'L10' | 'L20' | 'H2H')}>
            <option value="L5">Últimos 5</option>
            <option value="L10">Últimos 10</option>
            <option value="L20">Últimos 20</option>
            <option value="H2H">Cara a cara</option>
          </select>
        </label>
        <label className="sp-filter-pill">
          <span>Localía</span>
          <select value={venueFilter} onChange={e => setVenueFilter(e.target.value as 'all' | 'match_venue')}>
            <option value="all">Todos</option>
            <option value="match_venue">Localía de este partido</option>
          </select>
        </label>
        <label className="sp-filter-pill">
          <span>Nivel del rival</span>
          <select value={rivalTier} onChange={e => setRivalTier(e.target.value as 'all' | 'top6' | 'mid' | 'bottom')}>
            <option value="all">Todos</option>
            <option value="top6">Top 6 (1–6)</option>
            <option value="mid">Mitad (7–14)</option>
            <option value="bottom">Zona baja (15–20)</option>
          </select>
        </label>
        <label className="sp-filter-pill">
          <span>Periodo</span>
          <select disabled={!activeMarket.supportsPeriod} value={period} onChange={e => setPeriod(e.target.value as 'full' | 'ht' | '2h')}>
            <option value="full">Partido completo</option>
            <option value="ht">1ª parte</option>
            <option value="2h">2ª parte</option>
          </select>
        </label>
      </div>

      {/* Main 2-Column Layout */}
      <div className="sp-two-col">
        <div className="sp-main-col">
          {/* Chart Card */}
          <div className="sp-card sp-chart-card">
            <div className="sp-chart-head">
              <div>
                <h2>{headerTitle}</h2>
                <div className="sp-hitrate-row">
                  <span>
                    Tasa de acierto{' '}
                    <b className={hitRatePct >= 70 ? 'txt-green' : hitRatePct >= 45 ? 'txt-amber' : 'txt-red'}>
                      {hitRatePct}%
                    </b>
                  </span>
                  <span>
                    Partidos <b>{totalHits} de {totalCount}</b> {isNonNumeric ? 'cumplen' : direction === 'over' ? 'por encima' : 'por debajo'}
                  </span>
                  {!isNonNumeric && <span>Línea <b>{line}</b></span>}
                  {mcMatch && mcMatch.probabilidad != null && (
                    <span className="sp-mc-pill">
                      Monte Carlo: <b>{mcMatch.probabilidad.toFixed(1)}%</b>
                      {mcMatch.cuota != null && ` (@${mcMatch.cuota.toFixed(2)})`}
                    </span>
                  )}
                </div>
              </div>
            </div>

            {loading && !scout ? (
              <div className="sp-empty-chart">Cargando historial real de partidos…</div>
            ) : !combinedRows.length ? (
              <div className="sp-empty-chart">
                No hay suficientes partidos históricos en esta competición para el filtro elegido.
              </div>
            ) : (
              <>
                <div className={`sp-charts-grid ${showHomeChart && showAwayChart ? 'dual' : 'single'}`}>
                  {showHomeChart && scout && (
                    <div className="sp-team-chart">
                      <div className="sp-team-chart-head">
                        <div className="sp-tc-left">
                          <TeamCrest src={scout.home_logo} name={scout.home_team} />
                          <div>
                            <strong>{scout.home_team}</strong>
                            <small>{sample === 'H2H' ? 'Enfrentamientos directos' : `${activeMarket.label} del partido`}</small>
                          </div>
                        </div>
                        <div className="sp-tc-right">
                          <strong>{homeEvaluated.filter(r => r.hit).length}/{homeEvaluated.length}</strong>
                          <small>{isNonNumeric ? 'cumplen' : direction === 'over' ? 'por encima' : 'por debajo'}</small>
                        </div>
                      </div>
                      <div className="sp-bars-stage" style={{ gridTemplateColumns: `repeat(${homeEvaluated.length}, minmax(1.35rem, 1fr))` }}>
                        {!isNonNumeric && (
                          <div className="sp-threshold-line" style={{ bottom: `calc(60px + ${(lineBottomPct / 100) * 220}px)` }} />
                        )}
                        {homeEvaluated.map((row, idx) => (
                          <BarColumn
                            key={`${row.match.date_iso}-${idx}`}
                            match={row.match}
                            teamVal={row.team}
                            oppVal={row.opp}
                            hit={row.hit}
                            maxScale={maxChartVal}
                            teamName={scout.home_team}
                            showOppStack={scope === 'both'}
                            isBoolean={isNonNumeric}
                          />
                        ))}
                      </div>
                    </div>
                  )}

                  {showAwayChart && scout && (
                    <div className="sp-team-chart">
                      <div className="sp-team-chart-head">
                        <div className="sp-tc-left">
                          <TeamCrest src={scout.away_logo} name={scout.away_team} />
                          <div>
                            <strong>{scout.away_team}</strong>
                            <small>{activeMarket.label} del partido</small>
                          </div>
                        </div>
                        <div className="sp-tc-right">
                          <strong>{awayEvaluated.filter(r => r.hit).length}/{awayEvaluated.length}</strong>
                          <small>{isNonNumeric ? 'cumplen' : direction === 'over' ? 'por encima' : 'por debajo'}</small>
                        </div>
                      </div>
                      <div className="sp-bars-stage" style={{ gridTemplateColumns: `repeat(${awayEvaluated.length}, minmax(1.35rem, 1fr))` }}>
                        {!isNonNumeric && (
                          <div className="sp-threshold-line" style={{ bottom: `calc(60px + ${(lineBottomPct / 100) * 220}px)` }} />
                        )}
                        {awayEvaluated.map((row, idx) => (
                          <BarColumn
                            key={`${row.match.date_iso}-${idx}`}
                            match={row.match}
                            teamVal={row.team}
                            oppVal={row.opp}
                            hit={row.hit}
                            maxScale={maxChartVal}
                            teamName={scout.away_team}
                            showOppStack={scope === 'both'}
                            isBoolean={isNonNumeric}
                          />
                        ))}
                      </div>
                    </div>
                  )}
                </div>

                {/* Legend & Caption */}
                <div className="sp-legend-row">
                  <span><i className="leg-hit" />{isNonNumeric ? 'Cumple' : `Más de ${line}`}</span>
                  <span><i className="leg-miss" />{isNonNumeric ? 'No cumple' : `Menos de ${line}`}</span>
                  {scope === 'both' && !isNonNumeric && <span><i className="leg-opp" />{activeMarket.unit} del rival (más claro)</span>}
                  {!isNonNumeric && <span><i className="leg-line" />Línea {line}</span>}
                </div>
                <p className="sp-chart-caption">
                  Cada barra es un partido real{scope === 'both' && !isNonNumeric ? `: ${activeMarket.unit} del equipo más los del rival` : isNonNumeric ? ': estado real del mercado en cada encuentro' : `: ${activeMarket.unit} a favor del equipo (líneas individuales Winamax)`}. La tasa de acierto cuenta los {totalCount} partidos filtrados.
                </p>

                {/* L5 / L10 / L20 / H2H Interactive Strip */}
                <div className="sp-sample-strip">
                  {(['L5', 'L10', 'L20', 'H2H'] as const).map(sKey => (
                    <button
                      key={sKey}
                      type="button"
                      className={sample === sKey ? 'active' : ''}
                      onClick={() => setSample(sKey)}
                    >
                      <small>{sKey}</small>
                      <strong className={samplePcts[sKey] >= 70 ? 'txt-green' : samplePcts[sKey] >= 45 ? 'txt-amber' : 'txt-red'}>
                        {samplePcts[sKey]}%
                      </strong>
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>

          {/* Arma tu pick Card */}
          <div className="sp-card sp-builder-card">
            <div className="sp-builder-head">
              <h3>Arma tu pick</h3>
              <p>
                {selectionLabel}{scopeLabel} en {scout ? `${scout.home_team} vs ${scout.away_team}` : 'este partido'}
              </p>
            </div>

            <div className="sp-builder-group">
              <span>Mercado</span>
              <div className="sp-market-pills">
                {SCOUT_MARKETS.map(m => (
                  <button
                    key={m.key}
                    type="button"
                    className={marketKey === m.key ? 'active' : ''}
                    onClick={() => selectMarket(m)}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="sp-builder-group">
              <span>{activeMarket.kind === 'outcome' ? 'Selección' : activeMarket.kind === 'binary' ? 'Opción (Sí / No)' : scope === 'both' ? 'Línea (Partido)' : `Línea individual (${scope === 'home' ? scout?.home_team || 'Local' : scout?.away_team || 'Visitante'})`}</span>
              <div className="sp-line-row">
                {activeMarket.kind === 'outcome' ? (
                  <div className="sp-line-pills">
                    {(activeMarket.outcomes || []).map(oc => (
                      <button
                        key={oc.code}
                        type="button"
                        className={outcome === oc.code ? 'active' : ''}
                        onClick={() => { setOutcome(oc.code); setDirection('over') }}
                      >
                        {oc.label}
                      </button>
                    ))}
                  </div>
                ) : activeMarket.kind === 'binary' ? (
                  <div className="sp-line-pills">
                    <button type="button" className={direction === 'over' ? 'active' : ''} onClick={() => setDirection('over')}>Sí</button>
                    <button type="button" className={direction === 'under' ? 'active' : ''} onClick={() => setDirection('under')}>No</button>
                  </div>
                ) : (
                  <>
                    <label className="sp-dir-select">
                      <span>Dirección</span>
                      <select value={direction} onChange={e => setDirection(e.target.value as 'over' | 'under')}>
                        <option value="over">Más de</option>
                        <option value="under">Menos de</option>
                      </select>
                    </label>
                    <div className="sp-line-pills">
                      {currentLines.map(lv => (
                        <button
                          key={lv}
                          type="button"
                          className={line === lv ? 'active' : ''}
                          onClick={() => setLine(lv)}
                        >
                          {lv}
                        </button>
                      ))}
                    </div>
                  </>
                )}
              </div>
            </div>

            <button type="button" className="sp-save-pick-btn" disabled={!scout} onClick={handleSave}>
              <span>Guardar pick</span>
              {mcMatch && mcMatch.cuota != null && (
                <b>MC @{mcMatch.cuota.toFixed(2)} ({mcMatch.probabilidad?.toFixed(0)}%)</b>
              )}
            </button>
          </div>
        </div>

        {/* Right Sidebar: 3 Stacked Cards */}
        <aside className="sp-side-col">
          {/* Card 1: Picks destacados */}
          <div className="sp-card sp-side-card">
            <div className="sp-side-head">
              <h3>Picks de este partido</h3>
              <small>Últimos 10 partidos</small>
            </div>
            {featuredInsights.length ? (
              <div className="sp-insights-list">
                {featuredInsights.map(ins => (
                  <button
                    key={ins.label}
                    type="button"
                    className="sp-insight-row"
                    onClick={() => {
                      const def = SCOUT_MARKETS.find(m => m.key === ins.key)
                      if (def) selectMarket(def, 'both')
                      setScope('both')
                      setDirection(ins.dir)
                      setLine(ins.line)
                    }}
                  >
                    <div className="sp-ins-left">
                      <strong>{ins.label}</strong>
                      <small>{ins.hits}/{ins.total} últimos 10</small>
                    </div>
                    <div className="sp-ins-right">
                      <span className={`sp-ins-pct ${ins.pct >= 70 ? 'txt-green' : 'txt-amber'}`}>{ins.pct}%</span>
                      {ins.mcOdds != null && <small>MC @{ins.mcOdds.toFixed(2)}</small>}
                    </div>
                  </button>
                ))}
              </div>
            ) : (
              <p className="sp-muted-note">Selecciona un rival para ver picks históricos destacados.</p>
            )}
          </div>

          {/* Card 2: Enfrentamientos directos */}
          <div className="sp-card sp-side-card">
            <div className="sp-side-head">
              <h3>Enfrentamientos directos</h3>
              <small>{scout?.h2h.length || 0} partidos</small>
            </div>
            {scout && scout.h2h.length ? (
              <div className="sp-h2h-mini-list">
                {[...scout.h2h].reverse().slice(0, 6).map((m, idx) => {
                  const pair = extractStatPair(m, marketKey, 'both', period, outcome)
                  const tot = isNonNumeric ? (pair.boolHit ? 'Sí' : 'No') : String(pair.team + pair.opp)
                  return (
                    <div key={`${m.date_iso}-${idx}`} className="sp-h2h-mini-row">
                      <div className="sp-h2h-meta">
                        <span>{m.date_iso}</span>
                        <small>{m.match_home} {m.match_home_score}-{m.match_away_score} {m.match_away}</small>
                      </div>
                      <div className="sp-h2h-split">
                        <small>{pair.team} – {pair.opp} {activeMarket.unit}</small>
                        <b>{tot}</b>
                      </div>
                    </div>
                  )
                })}
              </div>
            ) : (
              <p className="sp-muted-note">Sin enfrentamientos directos recientes en LaLiga.</p>
            )}
          </div>

          {/* Card 3: Promedio últimos 10 */}
          <div className="sp-card sp-side-card">
            <div className="sp-side-head">
              <h3>{activeMarket.label} por partido</h3>
              <small>Promedio, últimos 10</small>
            </div>
            {avgSummaryRows.length ? (
              <table className="sp-avg-table">
                <thead>
                  <tr>
                    <th>Equipo</th>
                    <th>A favor</th>
                    <th>En contra</th>
                    <th>Total</th>
                  </tr>
                </thead>
                <tbody>
                  {avgSummaryRows.map((row, idx) => (
                    <tr key={`${row.team}-${row.tag}-${idx}`}>
                      <td>
                        <div className="sp-avg-team">
                          <TeamCrest src={row.logo} name={row.team} />
                          <div>
                            <b>{row.team}</b>
                            <small>{row.tag}</small>
                          </div>
                        </div>
                      </td>
                      <td>{row.forAvg.toFixed(1)}</td>
                      <td>{row.againstAvg.toFixed(1)}</td>
                      <td className="txt-white">{row.totalAvg.toFixed(1)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="sp-muted-note">Sin datos suficientes para calcular promedios.</p>
            )}
          </div>
        </aside>
      </div>
    </div>
  )
}
