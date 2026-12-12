<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import type { GraphEdge, GraphNode } from '../../api/nexus-knowledge'
import { buildGraphLayout, graphNodeRadius, graphPointBounds, stepGraphLayout } from '../../utils/graphLayout'

const props = defineProps<{ nodes: GraphNode[]; edges: GraphEdge[] }>()
const emit = defineEmits<{ focus: [name: string] }>()
const selectedId = ref('')
const svg = ref<SVGSVGElement>()
const markerId = useId()
const nodeById = computed(() => new Map(props.nodes.map(node => [node.id, node])))
const selected = computed(() => nodeById.value.get(selectedId.value))
const types = computed(() => [...new Set(props.nodes.map(node => node.type || '未分类'))])
const colors = ['var(--td-brand-color)', 'var(--td-success-color)', 'var(--td-warning-color)',
  'var(--td-error-color)', 'var(--td-brand-color-active)']
function color(type: string) {
  return colors[types.value.indexOf(type || '未分类') % colors.length] || colors[0]
}

const graph = computed(() => {
  const inputs = props.nodes.map(node => ({ slug: node.id, link_count: node.degree, title: node.name }))
  const { placements, clusters } = buildGraphLayout(inputs, props.edges, 1100, 680)
  const points = inputs.map(node => ({
    slug: node.slug, linkCount: node.link_count, ...(placements.get(node.slug) || { x: 0, y: 0 }),
    vx: 0, vy: 0, pinned: false,
  }))
  // Precompute a stable first frame for this bounded graph, with no animation loop.
  for (let alpha = 0.9; alpha > 0.06; alpha *= 0.94) stepGraphLayout(points, props.edges, placements, alpha)
  const byId = new Map(points.map(point => [point.slug, point]))
  const edges = props.edges.flatMap(edge => {
    const source = byId.get(edge.source)
    const target = byId.get(edge.target)
    if (!source || !target || source === target) return []
    const dx = target.x - source.x, dy = target.y - source.y
    const length = Math.hypot(dx, dy)
    if (length < 1) return []
    const gap = Math.min(length / 2, graphNodeRadius(target.linkCount) + 5)
    return [{ edge, source, x: target.x - dx / length * gap, y: target.y - dy / length * gap }]
  })
  const landmarks = new Set(clusters.flatMap(cluster => cluster.anchors))
  return { points, edges, landmarks }
})

const related = computed(() => props.edges.filter(edge => edge.source === selectedId.value || edge.target === selectedId.value))
const highlighted = computed(() => new Set([selectedId.value, ...related.value.flatMap(edge => [edge.source, edge.target])]))
const fitted = computed(() => {
  const bounds = graphPointBounds(graph.value.points)
  const width = Math.max(350, bounds.right - bounds.left + 144)
  const height = Math.max(260, bounds.bottom - bounds.top + 108)
  return { x: (bounds.left + bounds.right - width) / 2, y: (bounds.top + bounds.bottom - height) / 2, width, height }
})
const view = ref({ ...fitted.value })
let drag: { pointer: number; x: number; y: number } | undefined

watch(fitted, value => {
  view.value = { ...value }
  if (!selected.value) selectedId.value = ''
})

function zoom(factor: number) {
  const previous = view.value
  const width = Math.min(fitted.value.width * 2, Math.max(fitted.value.width / 5, previous.width * factor))
  const height = previous.height * (width / previous.width)
  view.value = { x: previous.x + (previous.width - width) / 2, y: previous.y + (previous.height - height) / 2, width, height }
}

function startPan(event: PointerEvent) {
  if (event.button !== 0 || !svg.value) return
  drag = { pointer: event.pointerId, x: event.clientX, y: event.clientY }
  svg.value.setPointerCapture(event.pointerId)
}
function pan(event: PointerEvent) {
  if (!drag || drag.pointer !== event.pointerId || !svg.value) return
  const box = svg.value.getBoundingClientRect()
  const scale = Math.max(view.value.width / box.width, view.value.height / box.height)
  view.value.x -= (event.clientX - drag.x) * scale
  view.value.y -= (event.clientY - drag.y) * scale
  drag = { pointer: event.pointerId, x: event.clientX, y: event.clientY }
}
function stopPan(event: PointerEvent) {
  if (drag?.pointer === event.pointerId) drag = undefined
}
function moveView(dx: number, dy: number) {
  view.value.x += view.value.width * dx
  view.value.y += view.value.height * dy
}
function nodeName(id: string) {
  return nodeById.value.get(id)?.name || id
}
</script>

<template>
  <div class="entity-graph" :class="{ 'has-selection': selected }">
    <div class="graph-stage">
      <svg ref="svg" class="graph-canvas" :viewBox="`${view.x} ${view.y} ${view.width} ${view.height}`"
        tabindex="0" role="group" aria-label="实体关系图，方向键平移，使用下方按钮缩放"
        @pointerdown="startPan" @pointermove="pan" @pointerup="stopPan" @pointercancel="stopPan"
        @lostpointercapture="stopPan" @keydown.left.self.prevent="moveView(-0.12, 0)"
        @keydown.right.self.prevent="moveView(0.12, 0)" @keydown.up.self.prevent="moveView(0, -0.12)"
        @keydown.down.self.prevent="moveView(0, 0.12)" @keydown.esc="selectedId = ''">
        <defs>
          <marker :id="markerId" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
            <path d="M 0 0 L 8 4 L 0 8 z" class="edge-arrow" />
          </marker>
        </defs>
        <line v-for="item in graph.edges" :key="item.edge.id" class="edge"
          :class="{ faded: selected && !related.includes(item.edge) }" :marker-end="`url(#${markerId})`"
          :x1="item.source.x" :y1="item.source.y" :x2="item.x" :y2="item.y" />
        <g v-for="point in graph.points" :key="point.slug" class="node"
          :class="{ active: selectedId === point.slug, faded: selected && !highlighted.has(point.slug) }"
          :transform="`translate(${point.x} ${point.y})`" role="button" tabindex="0"
          :aria-label="nodeName(point.slug)" :aria-pressed="selectedId === point.slug"
          @pointerdown.stop @click="selectedId = point.slug" @keydown.enter.prevent="selectedId = point.slug"
          @keydown.space.prevent="selectedId = point.slug">
          <title>{{ nodeName(point.slug) }}</title>
          <circle :r="graphNodeRadius(point.linkCount)" :fill="color(nodeById.get(point.slug)?.type || '')" />
          <text v-if="nodes.length <= 16 || graph.landmarks.has(point.slug) || (selected && highlighted.has(point.slug))"
            :x="graphNodeRadius(point.linkCount) + 7" y="4">{{ nodeName(point.slug) }}</text>
        </g>
      </svg>
      <div class="graph-navigation" aria-label="图谱缩放">
        <t-button shape="square" variant="outline" aria-label="缩小图谱" @click="zoom(1.25)"><t-icon name="remove" /></t-button>
        <t-button shape="square" variant="outline" aria-label="放大图谱" @click="zoom(0.8)"><t-icon name="add" /></t-button>
        <t-button variant="outline" @click="view = { ...fitted }">适应窗口</t-button>
      </div>
      <ul v-if="types.length > 1" class="graph-legend" aria-label="实体类型">
        <li v-for="type in types" :key="type"><span :style="{ background: color(type) }" />{{ type }}</li>
      </ul>
    </div>
    <aside v-if="selected" class="graph-detail" aria-label="实体详情">
      <div class="detail-heading">
        <h3>{{ selected.name }}</h3>
        <t-button variant="text" shape="square" aria-label="关闭实体详情" @click="selectedId = ''"><t-icon name="close" /></t-button>
      </div>
      <p class="type">{{ selected.type || '未分类' }} · {{ selected.degree }} 条关联</p>
      <p v-if="selected.description">{{ selected.description }}</p>
      <t-button size="small" variant="outline" @click="emit('focus', selected.name)">查看邻域</t-button>
      <ul v-if="related.length" class="relations">
        <li v-for="edge in related" :key="edge.id">
          <strong>{{ nodeName(edge.source) }} → {{ nodeName(edge.target) }}</strong>
          <p v-if="edge.description">{{ edge.description }}</p>
        </li>
      </ul>
    </aside>
  </div>
</template>

<style scoped>
.entity-graph { display: grid; min-width: 0; overflow: hidden; border: 1px solid var(--td-component-stroke); border-radius: var(--app-radius-lg); }
.has-selection { grid-template-columns: minmax(0, 1fr) minmax(220px, 290px); }
.graph-stage {
  position: relative; display: grid; min-width: 0; min-height: clamp(340px, 58vh, 760px); overflow: hidden;
  background: radial-gradient(circle, var(--td-component-stroke) 1px, transparent 1.5px) 0 0 / 22px 22px,
    var(--td-bg-color-container);
}
.graph-canvas { position: absolute; width: 100%; height: 100%; touch-action: none; cursor: grab; }
.graph-canvas:active { cursor: grabbing; }
.graph-canvas:focus-visible { outline: 2px solid var(--td-brand-color); outline-offset: -2px; }
.edge { stroke: var(--td-text-color-placeholder); stroke-width: 1.1; }
.edge-arrow { fill: var(--td-text-color-placeholder); }
.node { cursor: pointer; }
.node circle { stroke: var(--td-bg-color-container); stroke-width: 2; }
.node.active circle, .node:focus-visible circle { stroke: var(--td-text-color-primary); stroke-width: 3; }
.node text { font-size: 14px; fill: var(--td-text-color-primary); paint-order: stroke; stroke: var(--td-bg-color-container); stroke-width: 3; }
.faded { opacity: 0.24; }
.graph-navigation { position: absolute; right: 12px; bottom: 12px; display: flex; gap: 4px; }
.graph-navigation :deep(.t-button) { background: var(--td-bg-color-container); }
.graph-legend { align-self: end; justify-self: start; display: flex; flex-wrap: wrap; gap: 4px 12px; max-width: calc(100% - 168px); margin: 0 0 12px 12px; padding: 8px 10px; background: var(--td-bg-color-container); border-radius: var(--app-radius-md); font-size: var(--app-text-xs); list-style: none; z-index: 1; }
.graph-legend li { display: inline-flex; align-items: center; gap: 5px; }
.graph-legend span { width: 8px; height: 8px; border-radius: 50%; }
.graph-detail { min-width: 0; max-height: clamp(340px, 58vh, 760px); overflow: auto; padding: 16px; border-inline-start: 1px solid var(--td-component-stroke); overflow-wrap: anywhere; }
.detail-heading { display: flex; gap: 8px; align-items: center; justify-content: space-between; }
.detail-heading h3, .graph-detail p { margin: 0 0 8px; }
.type { color: var(--td-text-color-secondary); }
.relations { list-style: none; padding: 0; margin: 16px 0 0; }
.relations li { padding: 10px 0; border-top: 1px solid var(--td-component-stroke); }
@media (max-width: 850px) {
  .has-selection { grid-template-columns: minmax(0, 1fr); }
  .graph-detail { max-height: 320px; border-inline-start: 0; border-top: 1px solid var(--td-component-stroke); }
}
</style>
