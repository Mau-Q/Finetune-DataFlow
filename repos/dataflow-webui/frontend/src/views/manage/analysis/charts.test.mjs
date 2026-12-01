import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { compile } from '@vue/compiler-dom'
import * as Vue from 'vue'
import * as metrics from './metrics.js'

const { createRenderer, h, markRaw, nextTick } = Vue

const source = readFileSync(new URL('./index.vue', import.meta.url), 'utf8')
const logic = source.slice(source.indexOf('const STATUS_COLORS'), source.indexOf('</script>'))
const chartMarkup = source.slice(source.indexOf('<div class="charts-row">'), source.indexOf('<!-- Recent Executions -->'))
const renderChartMarkup = new Function('Vue', compile(chartMarkup, { prefixIdentifiers: true }).code)(Vue)

function node(tag) {
    return { tag, children: [], parent: null }
}

const renderer = createRenderer({
    createElement: node,
    createText: () => node('#text'),
    createComment: () => node('#comment'),
    setText() {},
    setElementText() {},
    patchProp() {},
    insert(child, parent, anchor) {
        const index = anchor ? parent.children.indexOf(anchor) : parent.children.length
        parent.children.splice(index, 0, child)
        child.parent = parent
    },
    remove(child) {
        const { parent } = child
        if (parent) parent.children.splice(parent.children.indexOf(child), 1)
        child.parent = null
    },
    parentNode: child => child.parent,
    nextSibling: child => child.parent?.children[child.parent.children.indexOf(child) + 1] ?? null
})

test('charts mount after async loading and remount when returning to the execution tab', async () => {
    const charts = []
    const pending = []
    const dependencies = {
        ...metrics, markRaw, mapState: () => ({}), useAppConfig: null, useTheme: null,
        operationErrorMessage: error => error.message,
        axios: {get: () => new Promise(resolve => pending.push(resolve))},
        Chart: class {
            constructor(canvas, config) {
                assert.equal(canvas.tag, 'canvas')
                assert.ok(canvas.parent)
                this.config = config
                this.destroyed = false
                charts.push(this)
            }
            destroy() {
                assert.equal(this.destroyed, false)
                this.destroyed = true
            }
        }
    }
    const component = new Function(...Object.keys(dependencies), logic.replace('export default', 'return'))(
        ...Object.values(dependencies))
    component.computed.local = () => key => key
    component.render = function () {
        if (this.loading) return h('p', 'Loading')
        if (this.activeTab === 'execution') return renderChartMarkup(this, [])
        return h('canvas', {ref: 'timelineCanvas'})
    }
    const app = renderer.createApp(component)
    const vm = app.mount(node('root'))
    const data = {
        success: true,
        data: {
            stats: {total: 56, completed: 13, failed: 22, cancelled: 21, by_executor_type: {pipeline: 56, operator: 0}},
            executions: [],
            pipeline_names: {}
        }
    }
    try {
        await nextTick()
        assert.equal(charts.length, 0)
        pending.shift()({data})
        await Promise.resolve()
        await nextTick()
        assert.deepEqual(charts.map(chart => chart.config.data.datasets[0].data), [[13, 0, 22, 21, 0], [56]])

        vm.activeTab = 'performance'
        await nextTick()
        assert.ok(charts.slice(0, 2).every(chart => chart.destroyed))
        assert.equal(charts.at(-1).config.type, 'line')
        vm.activeTab = 'execution'
        await nextTick()
        assert.deepEqual(charts.slice(-2).map(chart => chart.config.type), ['doughnut', 'bar'])

        const refresh = vm.fetchStats()
        await nextTick()
        assert.ok(charts.every(chart => chart.destroyed))
        pending.shift()({data})
        await refresh
        await nextTick()
        assert.deepEqual(charts.filter(chart => !chart.destroyed).map(chart => chart.config.type), ['doughnut', 'bar'])
    } finally {
        app.unmount()
    }
    assert.ok(charts.every(chart => chart.destroyed))
})
