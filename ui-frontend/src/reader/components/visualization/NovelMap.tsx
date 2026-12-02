import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react"
import type {
  Landmass,
  LocationConflict,
  MapLayoutItem,
  MapLocation,
  PortalInfo,
  RegionBoundary,
  TrajectoryPoint,
} from "@/reader/api/types"

export interface NovelMapProps {
  locations: MapLocation[]
  layout: MapLayoutItem[]
  allLocations?: MapLocation[]
  allLayout?: MapLayoutItem[]
  layoutMode?: "constraint" | "hierarchy" | "layered" | "geographic" | string
  layerType?: string
  terrainUrl?: string | null
  visibleLocationNames?: Set<string>
  revealedLocationNames?: Set<string>
  regionBoundaries?: RegionBoundary[]
  portals?: PortalInfo[]
  rivers?: { points: number[][]; width: number }[]
  roads?: { from: string; to: string; points: number[][] }[]
  landmasses?: Landmass[]
  shelves?: [number, number][][]
  trajectoryPoints?: TrajectoryPoint[]
  allTrajectoryPoints?: TrajectoryPoint[]
  currentLocation?: string | null
  stayDurations?: Map<string, number>
  playing?: boolean
  playIndex?: number
  canvasSize?: { width: number; height: number }
  spatialScale?: string
  focusLocation?: string | null
  locationConflicts?: LocationConflict[]
  collapsedChildCount?: Map<string, number>
  spaceTheme?: boolean
  editMode?: boolean
  onLocationClick?: (name: string) => void
  onLocationDragEnd?: (name: string, x: number, y: number) => void
  onPortalClick?: (targetLayerId: string) => void
  onToggleExpand?: (parentName: string) => void
}

export interface NovelMapHandle {
  fitToLocations: () => void
  getSvgElement: () => SVGSVGElement | null
}

const TIER_COLORS: Record<string, string> = {
  world: "var(--ds-info)",
  continent: "var(--ds-accent)",
  kingdom: "var(--ds-success)",
  region: "var(--ds-brand-pear)",
  city: "var(--ds-warning)",
  site: "var(--ds-error)",
  building: "var(--ds-warning)",
  default: "var(--ds-text-secondary)",
}

export const NovelMap = forwardRef<NovelMapHandle, NovelMapProps>(
  function NovelMap(
    {
      locations,
      layout,
      visibleLocationNames,
      regionBoundaries,
      portals,
      rivers,
      roads,
      trajectoryPoints,
      currentLocation,
      canvasSize = { width: 1600, height: 900 },
      focusLocation,
      editMode = false,
      onLocationClick,
      onLocationDragEnd,
      onPortalClick,
    },
    ref
  ) {
    const svgRef = useRef<SVGSVGElement | null>(null)
    const [pan, setPan] = useState({ x: 0, y: 0 })
    const [zoom, setZoom] = useState(1)
    const [isDraggingPan, setIsDraggingPan] = useState(false)
    const [dragStart, setDragStart] = useState({ x: 0, y: 0 })
    const [activeLocation, setActiveLocation] = useState<string | null>(null)
    const [draggingNode, setDraggingNode] = useState<{ name: string; startX: number; startY: number } | null>(null)

    // Name -> Layout map
    const layoutMap = useMemo(() => {
      const map = new Map<string, MapLayoutItem>()
      for (const item of layout) {
        map.set(item.name, item)
      }
      return map
    }, [layout])

    // Name -> Location map
    const locationMap = useMemo(() => {
      const map = new Map<string, MapLocation>()
      for (const loc of locations) {
        map.set(loc.name, loc)
      }
      return map
    }, [locations])

    // Filtered visible locations
    const visibleLocations = useMemo(() => {
      if (!visibleLocationNames || visibleLocationNames.size === 0) {
        return locations
      }
      return locations.filter((loc) => visibleLocationNames.has(loc.name))
    }, [locations, visibleLocationNames])

    // Fit to locations bounding box
    const fitToLocations = useCallback(() => {
      if (layout.length === 0) {
        setPan({ x: 0, y: 0 })
        setZoom(1)
        return
      }
      let minX = Infinity
      let maxX = -Infinity
      let minY = Infinity
      let maxY = -Infinity
      for (const item of layout) {
        if (item.x < minX) minX = item.x
        if (item.x > maxX) maxX = item.x
        if (item.y < minY) minY = item.y
        if (item.y > maxY) maxY = item.y
      }
      const padding = 100
      const w = Math.max(maxX - minX + padding * 2, 200)
      const h = Math.max(maxY - minY + padding * 2, 200)
      const svgW = svgRef.current?.clientWidth || canvasSize.width
      const svgH = svgRef.current?.clientHeight || canvasSize.height
      const scale = Math.min(svgW / w, svgH / h, 2.5)
      const centerX = (minX + maxX) / 2
      const centerY = (minY + maxY) / 2
      setZoom(scale)
      setPan({
        x: svgW / 2 - centerX * scale,
        y: svgH / 2 - centerY * scale,
      })
    }, [layout, canvasSize])

    useImperativeHandle(
      ref,
      () => ({
        fitToLocations,
        getSvgElement: () => svgRef.current,
      }),
      [fitToLocations]
    )

    // Center on initial mount if positions available
    useEffect(() => {
      fitToLocations()
    }, [fitToLocations])

    // Wheel zoom
    const handleWheel = (e: React.WheelEvent) => {
      e.preventDefault()
      const factor = e.deltaY < 0 ? 1.15 : 0.85
      const newZoom = Math.max(0.2, Math.min(5.0, zoom * factor))
      if (!svgRef.current) return
      const rect = svgRef.current.getBoundingClientRect()
      const mouseX = e.clientX - rect.left
      const mouseY = e.clientY - rect.top
      const newPanX = mouseX - (mouseX - pan.x) * (newZoom / zoom)
      const newPanY = mouseY - (mouseY - pan.y) * (newZoom / zoom)
      setZoom(newZoom)
      setPan({ x: newPanX, y: newPanY })
    }

    // Pan / Drag Handlers
    const handleMouseDown = (e: React.MouseEvent) => {
      if (e.button !== 0) return
      if (draggingNode) return
      setIsDraggingPan(true)
      setDragStart({ x: e.clientX - pan.x, y: e.clientY - pan.y })
    }

    const handleMouseMove = (e: React.MouseEvent) => {
      if (draggingNode) {
        const dx = (e.clientX - draggingNode.startX) / zoom
        const dy = (e.clientY - draggingNode.startY) / zoom
        const currentItem = layoutMap.get(draggingNode.name)
        if (currentItem) {
          currentItem.x += dx
          currentItem.y += dy
          setDraggingNode({ name: draggingNode.name, startX: e.clientX, startY: e.clientY })
        }
        return
      }
      if (isDraggingPan) {
        setPan({
          x: e.clientX - dragStart.x,
          y: e.clientY - dragStart.y,
        })
      }
    }

    const handleMouseUp = () => {
      if (draggingNode) {
        const item = layoutMap.get(draggingNode.name)
        if (item && onLocationDragEnd) {
          onLocationDragEnd(draggingNode.name, item.x, item.y)
        }
        setDraggingNode(null)
      }
      setIsDraggingPan(false)
    }

    // Trajectory Path Generation
    const trajectoryPathD = useMemo(() => {
      if (!trajectoryPoints || trajectoryPoints.length < 2) return ""
      const pts: string[] = []
      for (const tp of trajectoryPoints) {
        const item = layoutMap.get(tp.location)
        if (item) {
          pts.push(`${item.x},${item.y}`)
        }
      }
      if (pts.length < 2) return ""
      return `M ${pts.join(" L ")}`
    }, [trajectoryPoints, layoutMap])

    return (
      <div
        className="novel-map-container"
        style={{
          width: "100%",
          height: "100%",
          overflow: "hidden",
          position: "relative",
          backgroundColor: "var(--ds-canvas)",
          userSelect: "none",
        }}
      >
        <svg
          ref={svgRef}
          style={{ width: "100%", height: "100%", cursor: isDraggingPan ? "grabbing" : "grab" }}
          onWheel={handleWheel}
          onMouseDown={handleMouseDown}
          onMouseMove={handleMouseMove}
          onMouseUp={handleMouseUp}
          onMouseLeave={handleMouseUp}
        >
          <defs>
            <marker
              id="novel-map-arrow"
              viewBox="0 0 10 10"
              refX="6"
              refY="5"
              markerWidth="6"
              markerHeight="6"
              orient="auto-start-reverse"
            >
              <path d="M 0 1 L 8 5 L 0 9 z" fill="var(--ds-info)" />
            </marker>
            <filter id="novel-map-glow" x="-20%" y="-20%" width="140%" height="140%">
              <feGaussianBlur stdDeviation="3" result="blur" />
              <feComposite in="SourceGraphic" in2="blur" operator="over" />
            </filter>
          </defs>

          <g transform={`translate(${pan.x}, ${pan.y}) scale(${zoom})`}>
            {/* Region boundaries */}
            {regionBoundaries?.map((rb, idx) => {
              if (!rb.polygon || rb.polygon.length < 3) return null
              const pathD = `M ${rb.polygon.map(([x, y]) => `${x},${y}`).join(" L ")} Z`
              return (
                <path
                  key={`region-${rb.region_name || idx}`}
                  d={pathD}
                  fill="var(--ds-info)"
                  fillOpacity={0.06}
                  stroke="var(--ds-info)"
                  strokeWidth={1.5}
                  strokeDasharray="4 4"
                  strokeOpacity={0.3}
                />
              )
            })}

            {/* Rivers */}
            {rivers?.map((river, idx) => {
              if (!river.points || river.points.length < 2) return null
              const d = `M ${river.points.map((p) => `${p[0]},${p[1]}`).join(" L ")}`
              return (
                <path
                  key={`river-${idx}`}
                  d={d}
                  fill="none"
                  stroke="var(--ds-info)"
                  strokeWidth={river.width || 2}
                  strokeOpacity={0.4}
                  strokeLinecap="round"
                />
              )
            })}

            {/* Roads */}
            {roads?.map((road, idx) => {
              if (!road.points || road.points.length < 2) return null
              const d = `M ${road.points.map((p) => `${p[0]},${p[1]}`).join(" L ")}`
              return (
                <path
                  key={`road-${idx}`}
                  d={d}
                  fill="none"
                  stroke="var(--ds-border)"
                  strokeWidth={1.5}
                  strokeDasharray="3 3"
                  strokeOpacity={0.5}
                />
              )
            })}

            {/* Trajectory path */}
            {trajectoryPathD && (
              <path
                d={trajectoryPathD}
                fill="none"
                stroke="var(--ds-info)"
                strokeWidth={2.5}
                strokeDasharray="6 4"
                markerEnd="url(#novel-map-arrow)"
                strokeOpacity={0.8}
              />
            )}

            {/* Portals */}
            {portals?.map((portal, idx) => {
              const item = layoutMap.get(portal.source_location)
              if (!item) return null
              return (
                <g
                  key={`portal-${idx}`}
                  transform={`translate(${item.x}, ${item.y})`}
                  onClick={() => onPortalClick?.(portal.target_layer)}
                  style={{ cursor: "pointer" }}
                >
                  <circle r={18} fill="none" stroke="var(--ds-info)" strokeWidth={2} strokeDasharray="3 3" opacity={0.7} />
                  <text y={4} textAnchor="middle" fontSize={10} fill="var(--ds-info)">🌀</text>
                </g>
              )
            })}

            {/* Locations */}
            {visibleLocations.map((loc) => {
              const item = layoutMap.get(loc.name)
              if (!item) return null
              const isFocused = focusLocation === loc.name
              const isCurrent = currentLocation === loc.name
              const color = TIER_COLORS[loc.tier || "default"] || TIER_COLORS.default
              const radius = Math.max(6, Math.min(18, 6 + Math.log2(loc.mention_count || 1) * 2))

              return (
                <g
                  key={`loc-${loc.id || loc.name}`}
                  transform={`translate(${item.x}, ${item.y})`}
                  style={{ cursor: editMode ? "move" : "pointer" }}
                  onClick={() => {
                    setActiveLocation(loc.name)
                    onLocationClick?.(loc.name)
                  }}
                  onMouseDown={(e) => {
                    if (editMode) {
                      e.stopPropagation()
                      setDraggingNode({ name: loc.name, startX: e.clientX, startY: e.clientY })
                    }
                  }}
                >
                  {/* Focus / Current ring */}
                  {(isFocused || isCurrent) && (
                    <circle
                      r={radius + 6}
                      fill="none"
                      stroke={isCurrent ? "var(--ds-error)" : "var(--ds-info)"}
                      strokeWidth={2}
                      filter="url(#novel-map-glow)"
                      opacity={0.8}
                    />
                  )}

                  {/* Base Circle */}
                  <circle
                    r={radius}
                    fill={color}
                    fillOpacity={0.85}
                    stroke="var(--ds-canvas)"
                    strokeWidth={1.5}
                  />

                  {/* Label */}
                  <text
                    y={radius + 14}
                    textAnchor="middle"
                    fontSize={11}
                    fontWeight={isFocused || isCurrent ? "bold" : "normal"}
                    fill={isFocused || isCurrent ? "var(--ds-info)" : "var(--ds-text-primary)"}
                    style={{ textShadow: "0 1px 3px var(--ds-scrim)" }}
                  >
                    {loc.name}
                  </text>
                </g>
              )
            })}
          </g>
        </svg>

        {/* Selected location mini HUD */}
        {activeLocation && locationMap.has(activeLocation) && (
          <div
            style={{
              position: "absolute",
              bottom: 16,
              left: 16,
              padding: "8px 12px",
              borderRadius: 6,
              background: "var(--ds-surface-elevated)",
              border: "1px solid var(--ds-border)",
              fontSize: 12,
              color: "var(--ds-text-primary)",
              boxShadow: "var(--ds-shadow-floating)",
              display: "flex",
              alignItems: "center",
              gap: 8,
            }}
          >
            <strong>{activeLocation}</strong>
            <span style={{ color: "var(--ds-text-secondary)" }}>
              {locationMap.get(activeLocation)?.type} · {locationMap.get(activeLocation)?.tier || "地点"} ·{" "}
              {locationMap.get(activeLocation)?.mention_count || 1}次提及
            </span>
            <button
              onClick={() => setActiveLocation(null)}
              style={{
                background: "transparent",
                border: "none",
                color: "var(--ds-text-secondary)",
                cursor: "pointer",
                padding: "0 4px",
              }}
            >
              ✕
            </button>
          </div>
        )}
      </div>
    )
  }
)

NovelMap.displayName = "NovelMap"
