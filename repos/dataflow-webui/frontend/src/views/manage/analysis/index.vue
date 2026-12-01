<template>
    <div class="df-analysis-container" :class="[{ dark: theme === 'dark' }]">
        <div class="major-container">
            <p v-if="error" role="alert">{{ error }} <button @click="fetchStats">重试</button></p><div class="title-block">
                <div class="title-content">
                    <p class="main-title">{{ local('Analysis & Metrics') }}</p>
                    <p class="sub-title">{{ local('Pipeline performance and execution statistics') }}</p>
                </div>
                <div class="title-actions">
                    <fv-button :theme="theme" icon="Refresh" border-radius="6" 
                        style="width: 36px; height: 36px"
                        :title="local('Refresh')" @click="fetchStats">
                    </fv-button>
                </div>
            </div>

            <!-- Loading -->
            <div v-if="loading" class="empty-block">
                <i class="ms-Icon ms-Icon--ProgressRingDots empty-icon"></i>
                <p class="empty-title">{{ local('Loading') }}...</p>
            </div>

            <template v-else>
                <!-- Summary Cards -->
                <div class="stat-cards">
                    <div v-for="card in summaryCards" :key="card.key" class="stat-card"
                        :style="{ borderLeft: `4px solid ${card.color}` }">
                        <p class="stat-card-value" :style="{ color: card.color }">{{ stats[card.key] ?? 0 }}</p>
                        <p class="stat-card-label">{{ local(card.label) }}</p>
                    </div>
                </div>

                <!-- Tabs for different views -->
                <div class="analysis-tabs">
                    <div class="tabs-header">
                        <button v-for="tab in tabs" :key="tab.id" 
                            class="tab-button"
                            :class="{ active: activeTab === tab.id }"
                            @click="activeTab = tab.id">
                            <i :class="`ms-Icon ms-Icon--${tab.icon}`"></i>
                            {{ local(tab.label) }}
                        </button>
                    </div>

                    <!-- Execution Stats Tab -->
                    <div v-if="activeTab === 'execution'" class="tab-content">
                        <div class="charts-row">
                            <!-- Status Pie -->
                            <div class="chart-block">
                                <p class="chart-title">{{ local('Task Status Distribution') }}</p>
                                <div class="chart-container" style="height: 220px;">
                                    <canvas v-if="statusValues.some(value => value > 0)" ref="pieCanvas"></canvas>
                                    <p v-else class="chart-empty">{{ local('No executions yet') }}</p>
                                </div>
                            </div>

                            <!-- Executor Type Bar -->
                            <div class="chart-block">
                                <p class="chart-title">{{ local('Executor Type') }}</p>
                                <div class="chart-container" style="height: 220px;">
                                    <canvas v-if="executorCounts.length" ref="barCanvas"></canvas>
                                    <p v-else class="chart-empty">{{ local('No executions yet') }}</p>
                                </div>
                            </div>
                        </div>

                        <!-- Recent Executions -->
                        <div class="recent-block">
                            <p class="chart-title">{{ local('Recent Executions') }}</p>
                            <div class="execution-list" :class="[{ dark: theme === 'dark' }]">
                                <div v-if="!executions.length" class="empty-block small">
                                    <i class="ms-Icon ms-Icon--Info empty-icon small-icon"></i>
                                    <p class="empty-title">{{ local('No executions yet') }}</p>
                                </div>
                                <div v-for="(exec, i) in executions.slice(0, 15)" :key="i" class="exec-row">
                                    <div class="exec-status-dot" :style="{ background: statusColor(exec.status) }"></div>
                                    <div class="exec-info">
                                        <router-link v-if="canOpenWorkflow" class="exec-id" :to="{path:'/m',query:{task:exec.task_id}}" :title="exec.task_id">{{ exec.name || exec.pipeline_name || pipelineNames[exec.pipeline_id] || exec.task_id }}</router-link>
                                        <span v-else class="exec-id" :title="exec.task_id">{{ exec.name || exec.pipeline_name || pipelineNames[exec.pipeline_id] || exec.task_id }}</span>
                                        <p class="exec-pipeline">{{ exec.task_id }} · {{ pipelineNames[exec.pipeline_id] || exec.pipeline_id || local('Custom') }}</p>
                                    </div>
                                    <span class="exec-badge" :style="{ background: statusBg(exec.status), color: statusColor(exec.status) }">
                                        {{ statusLabel(exec.status) }}
                                    </span>
                                    <p class="exec-time">{{ formatTime(exec.started_at || exec.created_at) }}</p>
                                </div>
                            </div>
                        </div>
                    </div>

                    <!-- Performance Metrics Tab -->
                    <div v-if="activeTab === 'performance'" class="tab-content">
                        <div class="metrics-grid">
                            <div class="metric-card" :class="[{ dark: theme === 'dark' }]">
                                <p class="metric-label">{{ local('Avg Execution Time') }}</p>
                                <p class="metric-value">{{ avgExecutionTime }}</p>
                            </div>
                            <div class="metric-card" :class="[{ dark: theme === 'dark' }]">
                                <p class="metric-label">{{ local('Success Rate') }}</p>
                                <p class="metric-value">{{ successRate }}%</p>
                            </div>
                            <div class="metric-card" :class="[{ dark: theme === 'dark' }]">
                                <p class="metric-label">{{ local('Avg Tasks/Pipeline') }}</p>
                                <p class="metric-value">{{ avgTasksPerPipeline }}</p>
                            </div>
                            <div class="metric-card" :class="[{ dark: theme === 'dark' }]">
                                <p class="metric-label">{{ local('Failed Executions') }}</p>
                                <p class="metric-value" style="color: rgba(255, 59, 48, 1)">{{ failureCount }}</p>
                            </div>
                        </div>

                        <!-- Performance Timeline Chart -->
                        <div class="chart-block">
                            <p class="chart-title">{{ local('Execution Timeline') }}</p>
                            <div class="chart-container" style="height: 300px;">
                                <canvas ref="timelineCanvas"></canvas>
                            </div>
                        </div>
                    </div>

                    <!-- Operator Stats Tab -->
                    <div v-if="activeTab === 'operators'" class="tab-content">
                        <div class="operators-section">
                            <p class="section-title">{{ local('Top Operators') }}</p>
                            <div class="operators-grid">
                                <div v-if="!topOperators.length" class="empty-block small">
                                    <p class="empty-title">{{ local('No operator data available') }}</p>
                                </div>
                                <div v-for="(op, i) in topOperators.slice(0, 6)" :key="i" class="operator-card">
                                    <div class="op-header">
                                        <p class="op-name">{{ op.name }}</p>
                                        <span class="op-type-badge" :class="op.type">{{ op.type }}</span>
                                    </div>
                                    <div class="op-stat">
                                        <span class="op-label">{{ local('Executions') }}</span>
                                        <span class="op-value">{{ op.executions }}</span>
                                    </div>
                                    <div class="op-stat">
                                        <span class="op-label">{{ local('Success Rate') }}</span>
                                        <span class="op-value">{{ op.terminal_count > 0 ? Math.round((op.success_count / op.terminal_count) * 100) : 0 }}%</span>
                                    </div>
                                    <div class="op-stat">
                                        <span class="op-label">{{ local('Avg Time') }}</span>
                                        <span class="op-value">{{ op.avg_time }}ms</span>
                                    </div>
                                </div>
                            </div>
                        </div>
                    </div>

                    <!-- Data Quality Tab -->
                    <div v-if="activeTab === 'quality'" class="tab-content">
                        <div class="quality-section">
                            <p class="section-title">{{ local('运行记录指标') }}</p>
                            
                            <p>以下比例基于任务记录，不代表生成数据质量。完成与失败占比以全部任务为分母；成功率以已结束任务（含取消）为分母。耗时只统计具有有效起止时间的任务。</p><div class="quality-metrics">
                                <div class="quality-item">
                                    <p class="quality-label">{{ local('任务完成占比') }}</p>
                                    <div class="quality-bar">
                                        <div class="quality-fill" :style="{ width: pipelineStability + '%', background: 'rgba(52, 199, 89, 0.7)' }"></div>
                                    </div>
                                    <p class="quality-percent">{{ pipelineStability }}%</p>
                                </div>
                                <div class="quality-item">
                                    <p class="quality-label">{{ local('完整耗时记录占比') }}</p>
                                    <div class="quality-bar">
                                        <div class="quality-fill" :style="{ width: dataCompleteness + '%', background: 'rgba(0, 122, 255, 0.7)' }"></div>
                                    </div>
                                    <p class="quality-percent">{{ dataCompleteness }}%</p>
                                </div>
                                <div class="quality-item">
                                    <p class="quality-label">{{ local('任务失败占比') }}</p>
                                    <div class="quality-bar">
                                        <div class="quality-fill" :style="{ width: systemReliability + '%', background: 'rgba(255, 159, 10, 0.7)' }"></div>
                                    </div>
                                    <p class="quality-percent">{{ systemReliability }}%</p>
                                </div>
                            </div>

                            <!-- Quality Details -->
                            <div class="quality-details">
                                <div class="detail-item">
                                    <span class="detail-label">{{ local('Tasks Completed') }}</span>
                                    <span class="detail-value">{{ stats.completed || 0 }}</span>
                                </div>
                                <div class="detail-item">
                                    <span class="detail-label">{{ local('Error Rate') }}</span>
                                    <span class="detail-value">{{ errorRate }}%</span>
                                </div>
                                <div class="detail-item">
                                    <span class="detail-label">{{ local('Avg Pipeline Duration') }}</span>
                                    <span class="detail-value">{{ avgPipelineDuration }}</span>
                                </div>
                                <div class="detail-item">
                                    <span class="detail-label">{{ local('Pipelines Run') }}</span>
                                    <span class="detail-value">{{ uniquePipelines }}</span>
                                </div>
                            </div>
                        </div>
                    </div>
                </div>
            </template>
        </div>
    </div>
</template>

<script>
import axios from 'axios'
import { mapState } from 'pinia'
import { markRaw } from 'vue'
import { operationErrorMessage } from '@/components/manage/team/permissions'
import { canonicalStatus, durationMs, averageDuration, terminalSuccessRate, statusLabel } from './metrics.js'
import { useAppConfig } from '@/stores/appConfig'
import { useTheme } from '@/stores/theme'
import {
    Chart,
    DoughnutController,
    BarController,
    LineController,
    ArcElement,
    BarElement,
    PointElement,
    LineElement,
    CategoryScale,
    LinearScale,
    Tooltip,
    Legend
} from 'chart.js'

Chart.register(
    DoughnutController, BarController, LineController,
    ArcElement, BarElement, PointElement, LineElement,
    CategoryScale, LinearScale, Tooltip, Legend
)

const STATUS_COLORS = {
    completed: 'rgba(52, 199, 89, 1)',
    running: 'rgba(0, 122, 255, 1)',
    queued: 'rgba(255, 159, 10, 1)',
    pending: 'rgba(255, 159, 10, 1)',
    failed: 'rgba(255, 59, 48, 1)',
    cancelled: 'rgba(142, 142, 147, 1)'
}

const STATUS_BG = {
    completed: 'rgba(52, 199, 89, 0.12)',
    running: 'rgba(0, 122, 255, 0.12)',
    queued: 'rgba(255, 159, 10, 0.12)',
    pending: 'rgba(255, 159, 10, 0.12)',
    failed: 'rgba(255, 59, 48, 0.12)',
    cancelled: 'rgba(142, 142, 147, 0.12)'
}
const CHART_STATUSES = ['completed', 'running', 'failed', 'cancelled', 'queued']

export default {
    inject: { teamWorkspace: { default: null } },
    data() {
        return {
            loading: false, error: '', chartActive: true,
            stats: {}, pipelineNames:{},
            executions: [],
            pieChart: null,
            barChart: null,
            timelineChart: null,
            activeTab: 'execution',
            topOperators: [],
            summaryCards: [
                { key: 'total', label: 'Total', color: 'rgba(69, 98, 213, 1)' },
                { key: 'completed', label: 'Success', color: STATUS_COLORS.completed },
                { key: 'running', label: 'Running', color: STATUS_COLORS.running },
                { key: 'failed', label: 'Failed', color: STATUS_COLORS.failed }
            ],
            tabs: [
                { id: 'execution', label: 'Executions', icon: 'ProcessMetaTask' },
                { id: 'performance', label: 'Performance', icon: 'SpeedHigh' },
                { id: 'operators', label: 'Operators', icon: 'PlugDisconnected' },
                { id: 'quality', label: '运行指标', icon: 'CheckedOutline' }
            ]
        }
    },
    computed: {
        chartState() {
            return this.chartActive && !this.loading ? [this.activeTab, this.theme] : null
        },
        statusValues() {
            return CHART_STATUSES.map(status => this.stats[status] ?? 0)
        },
        executorCounts() {
            return Object.entries(this.stats.by_executor_type ?? {}).filter(([, count]) => count > 0)
        },
        canOpenWorkflow() {
            return !this.teamWorkspace || this.teamWorkspace.project.value?.permissions?.includes('workflow.view')
        },
        ...mapState(useAppConfig, ['local']),
        ...mapState(useTheme, ['theme', 'gradient']),
        avgExecutionTime() { return averageDuration(this.executions) },
        successRate() { return terminalSuccessRate(this.stats) },
        failureCount() {
            return this.stats.failed || 0
        },
        errorRate() {
            if (!this.stats.total) return 0
            return Math.round(((this.stats.failed || 0) / this.stats.total) * 100)
        },
        avgTasksPerPipeline() {
            if (!this.uniquePipelines) return 0
            return Math.round(this.executions.filter(e=>e.pipeline_id).length / this.uniquePipelines)
        },
        uniquePipelines() {
            const pipelines = new Set()
            this.executions.forEach(e => {
                if (e.pipeline_id) pipelines.add(e.pipeline_id)
            })
            return pipelines.size
        },
        pipelineStability() { return this.stats.total ? Math.round((this.stats.completed || 0)/this.stats.total*100) : 0 },
        dataCompleteness() {
            if(!this.executions.length)return 0
            return Math.round(this.executions.filter(e=>durationMs(e)!==null).length/this.executions.length*100)
        },
        systemReliability() { return this.errorRate },
        avgPipelineDuration() {
            return this.avgExecutionTime
        }
    },
    watch: {
        chartState: {
            flush: 'post',
            handler: 'renderCharts'
        }
    },
    mounted() {
        this.fetchStats()
    },
    activated() {
        this.chartActive = true
    },
    deactivated() {
        this.chartActive = false
    },
    beforeUnmount() {
        this.destroyCharts()
    },
    methods: {
        statusLabel,
        async fetchStats() {
            if (this.loading) return
            this.loading = true
            this.error = ''
            try {
                const { data } = await axios.get('/api/v1/visualization/analysis')
                if (!data.success) throw new Error(data.message || '统计请求失败')
                const { stats, executions, pipeline_names } = data.data
                this.stats = {...stats, completed: stats.completed ?? stats.success ?? 0, queued: stats.queued ?? stats.pending ?? 0}
                this.pipelineNames = pipeline_names
                this.executions = executions.map(e => ({...e, status: canonicalStatus(e.status)})).sort((a, b) => {
                    const ta = a.started_at || a.created_at || ''
                    const tb = b.started_at || b.created_at || ''
                    return tb.localeCompare(ta)
                })
                this.analyzeOperators()
            } catch (error) {
                this.error = operationErrorMessage(error, '统计加载失败，请重试')
            } finally {
                this.loading = false
            }
        },
        destroyCharts() {
            for (const key of ['pieChart', 'barChart', 'timelineChart']) {
                this[key]?.destroy()
                this[key] = null
            }
        },
        renderCharts(state) {
            this.destroyCharts()
            if (state?.[0] === 'execution') {
                this.renderPie()
                this.renderBar()
            } else if (state?.[0] === 'performance') {
                this.renderTimeline()
            }
        },
        analyzeOperators() {
            const operatorMap = new Map()
            this.executions.forEach(exec => {
                // Track individual operators/executors by executor_name or pipeline_id
                const key = exec.executor_name || exec.pipeline_id
                if (key) {
                    if (!operatorMap.has(key)) {
                        operatorMap.set(key, {
                            name: key,
                            executions: 0,
                            success_count: 0, terminal_count:0,
                            total_time: 0, timed_count: 0,
                            avg_time: 0,
                            type: exec.executor_type || (exec.pipeline_id ? 'pipeline' : 'unknown')
                        })
                    }
                    const op = operatorMap.get(key)
                    op.executions++
                    if (['completed','failed','cancelled'].includes(exec.status))op.terminal_count++
                    if (exec.status === 'completed') op.success_count++
                    // Use completed_at (standard field) or ended_at as fallback
                    const endTime = exec.completed_at || exec.ended_at
                    if (exec.started_at && endTime) {
                        const time = new Date(endTime) - new Date(exec.started_at)
                        if(Number.isFinite(time) && time>=0){op.total_time += time;op.timed_count++}
                    }
                }
            })
            
            this.topOperators = Array.from(operatorMap.values())
                .map(op => ({
                    ...op,
                    avg_time: op.timed_count > 0 ? Math.round(op.total_time / op.timed_count) : '—'
                }))
                .sort((a, b) => b.executions - a.executions)
        },
        renderPie() {
            if (!this.$refs.pieCanvas) return
            const statuses = CHART_STATUSES

            const isDark = this.theme === 'dark'
            this.pieChart = markRaw(new Chart(this.$refs.pieCanvas, {
                type: 'doughnut',
                data: {
                    labels: statuses.map(statusLabel),
                    datasets: [{
                        data: this.statusValues,
                        backgroundColor: statuses.map(s => STATUS_COLORS[s] || 'rgba(200,200,200,0.5)'),
                        borderWidth: 2,
                        borderColor: isDark ? 'rgba(36,36,36,1)' : 'rgba(255,255,255,1)'
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    cutout: '60%',
                    plugins: {
                        legend: {
                            display: true,
                            position: 'right',
                            labels: {
                                color: isDark ? 'rgba(245,245,245,0.85)' : 'rgba(0,0,0,0.7)',
                                boxWidth: 12,
                                padding: 10,
                                font: { size: 12 }
                            }
                        },
                        tooltip: {
                            callbacks: {
                                label: (ctx) => ` ${ctx.label}: ${ctx.parsed}`
                            }
                        }
                    }
                }
            }))
        },
        renderBar() {
            if (!this.$refs.barCanvas) return
            const isDark = this.theme === 'dark'
            const types = this.executorCounts.map(([type]) => type)
            const values = this.executorCounts.map(([, count]) => count)
            const tickColor = isDark ? 'rgba(245,245,245,0.85)' : 'rgba(0,0,0,0.7)'
            const gridColor = isDark ? 'rgba(200,200,200,0.1)' : 'rgba(120,120,120,0.1)'

            this.barChart = markRaw(new Chart(this.$refs.barCanvas, {
                type: 'bar',
                data: {
                    labels: types.map(t => ({operator:'算子',pipeline:'Pipeline',unknown:'未记录'}[t] || t)),
                    datasets: [{
                        data: values,
                        backgroundColor: types.map((_, i) => `hsla(${(i * 120 + 220) % 360}, 70%, 55%, 0.5)`),
                        borderColor: types.map((_, i) => `hsla(${(i * 120 + 220) % 360}, 70%, 45%, 0.8)`),
                        borderWidth: 1,
                        borderRadius: 6,
                        barThickness: 40
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: { display: false },
                        tooltip: {
                            callbacks: {
                                label: (ctx) => ` Count: ${ctx.parsed.y}`
                            }
                        }
                    },
                    scales: {
                        x: {
                            grid: { display: false },
                            ticks: { color: tickColor }
                        },
                        y: {
                            beginAtZero: true,
                            grid: { color: gridColor },
                            ticks: { color: tickColor, precision: 0 }
                        }
                    }
                }
            }))
        },
        renderTimeline() {
            if (!this.$refs.timelineCanvas) return
            
            const isDark = this.theme === 'dark'
            const last24 = this.getLastNHours(24)
            const successCounts = last24.map(hour => {
                return this.executions.filter(e => {
                    if (!e.started_at) return false
                    const execHour = new Date(e.started_at).getHours()
                    return execHour === hour && e.status === 'completed'
                }).length
            })
            
            const failedCounts = last24.map(hour => {
                return this.executions.filter(e => {
                    if (!e.started_at) return false
                    const execHour = new Date(e.started_at).getHours()
                    return execHour === hour && e.status === 'failed'
                }).length
            })
            
            const tickColor = isDark ? 'rgba(245,245,245,0.85)' : 'rgba(0,0,0,0.7)'
            const gridColor = isDark ? 'rgba(200,200,200,0.1)' : 'rgba(120,120,120,0.1)'
            
            this.timelineChart = markRaw(new Chart(this.$refs.timelineCanvas, {
                type: 'line',
                data: {
                    labels: last24.map(h => `${h}:00`),
                    datasets: [
                        {
                            label: 'Success',
                            data: successCounts,
                            borderColor: STATUS_COLORS.completed,
                            backgroundColor: 'rgba(52, 199, 89, 0.1)',
                            tension: 0.3,
                            fill: true,
                            pointRadius: 3,
                            pointBackgroundColor: STATUS_COLORS.completed
                        },
                        {
                            label: 'Failed',
                            data: failedCounts,
                            borderColor: STATUS_COLORS.failed,
                            backgroundColor: 'rgba(255, 59, 48, 0.1)',
                            tension: 0.3,
                            fill: true,
                            pointRadius: 3,
                            pointBackgroundColor: STATUS_COLORS.failed
                        }
                    ]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: { display: true },
                        tooltip: {
                            mode: 'index',
                            intersect: false
                        }
                    },
                    scales: {
                        x: {
                            grid: { color: gridColor },
                            ticks: { color: tickColor }
                        },
                        y: {
                            beginAtZero: true,
                            grid: { color: gridColor },
                            ticks: { color: tickColor, precision: 0 }
                        }
                    }
                }
            }))
        },
        getLastNHours(n) {
            const hours = []
            for (let i = n - 1; i >= 0; i--) {
                const date = new Date()
                date.setHours(date.getHours() - i)
                hours.push(date.getHours())
            }
            return hours
        },
        statusColor(status) {
            return STATUS_COLORS[status] || 'rgba(142,142,147,1)'
        },
        statusBg(status) {
            return STATUS_BG[status] || 'rgba(142,142,147,0.12)'
        },
        formatTime(iso) {
            if (!iso) return '—'
            try {
                const d = new Date(iso)
                return d.toLocaleString()
            } catch {
                return iso
            }
        }
    }
}
</script>

<style lang="scss" scoped>
.df-analysis-container {
    position: relative;
    width: auto;
    height: 100%;
    min-width: 0;
    min-height: 0;
    flex: 1 1 0;
    box-sizing: border-box;
    background: rgba(250, 250, 250, 1);
    overflow-x: hidden;
    overflow-y: auto;

    &.dark {
        background: rgba(36, 36, 36, 1);

        .stat-card {
            background: rgba(50, 50, 50, 1);
            box-shadow: 0 1px 4px rgba(0, 0, 0, 0.3);

            .stat-card-label {
                color: rgba(200, 200, 200, 0.7);
            }
        }

        .chart-block {
            background: rgba(50, 50, 50, 1);
            box-shadow: 0 1px 4px rgba(0, 0, 0, 0.3);

            .chart-title {
                color: rgba(245, 245, 245, 0.9);
            }
        }

        .recent-block {
            .chart-title {
                color: rgba(245, 245, 245, 0.9);
            }
        }

        .execution-list.dark {
            background: rgba(50, 50, 50, 1);
            box-shadow: 0 1px 4px rgba(0, 0, 0, 0.3);

            .exec-row {
                border-bottom-color: rgba(255, 255, 255, 0.06);

                .exec-id {
                    color: rgba(245, 245, 245, 0.85);
                }

                .exec-pipeline {
                    color: rgba(200, 200, 200, 0.5);
                }

                .exec-time {
                    color: rgba(200, 200, 200, 0.5);
                }
            }
        }

        .metric-card {
            background: rgba(50, 50, 50, 1);
            box-shadow: 0 1px 4px rgba(0, 0, 0, 0.3);

            .metric-label {
                color: rgba(200, 200, 200, 0.7);
            }
            .metric-value {
                color: rgba(100, 200, 255, 1);
            }
        }

        .operator-card {
            background: rgba(50, 50, 50, 1);
            
            .op-header {
                .op-name {
                    color: rgba(100, 200, 255, 1);
                }
                
                .op-type-badge {
                    &.pipeline {
                        background: rgba(100, 200, 255, 0.25);
                        color: rgba(150, 220, 255, 1);
                    }
                    
                    &.operator {
                        background: rgba(52, 199, 89, 0.25);
                        color: rgba(120, 220, 140, 1);
                    }
                    
                    &.unknown {
                        background: rgba(120, 120, 120, 0.3);
                        color: rgba(180, 180, 180, 1);
                    }
                }
            }
            
            .op-stat {
                color: rgba(200, 200, 200, 1);
            }
        }

        .tabs-header {
            border-bottom-color: rgba(70, 70, 70, 1);

            .tab-button {
                color: rgba(150, 150, 150, 1);
                &.active {
                    color: rgba(100, 200, 255, 1);
                    border-color: rgba(100, 200, 255, 1);
                }
            }
        }

        .quality-item {
            .quality-label {
                color: rgba(200, 200, 200, 1);
            }
        }

        .quality-details {
            .detail-item {
                background: rgba(45, 45, 45, 1);
            }
        }
    }

    .major-container {
        position: relative;
        width: 100%;
        max-width: 1200px;
        margin: 0 auto;
        padding: 20px 24px 40px;
        box-sizing: border-box;

        .title-block {
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 24px;
            padding-bottom: 16px;
            border-bottom: 1px solid rgba(200, 200, 200, 0.2);

            .title-content {
                .main-title {
                    font-size: 28px;
                    font-weight: 700;
                    color: rgba(0, 0, 0, 0.85);
                    margin: 0 0 4px 0;
                }
                .sub-title {
                    font-size: 13px;
                    color: rgba(120, 120, 120, 1);
                    margin: 0;
                }
            }

            .title-actions {
                display: flex;
                gap: 10px;
            }
        }
    }

    .stat-cards {
        display: grid;
        grid-template-columns: repeat(4, 1fr);
        gap: 14px;
        margin-bottom: 20px;

        @media (max-width: 900px) {
            grid-template-columns: repeat(2, 1fr);
        }

        .stat-card {
            background: rgba(255, 255, 255, 1);
            border-radius: 10px;
            padding: 16px 18px;
            box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08);

            .stat-card-value {
                font-size: 32px;
                font-weight: 700;
                line-height: 1;
                margin-bottom: 6px;
            }

            .stat-card-label {
                font-size: 13px;
                color: rgba(0, 0, 0, 0.5);
                margin: 0;
            }
        }
    }

    .analysis-tabs {
        .tabs-header {
            display: flex;
            gap: 4px;
            border-bottom: 1px solid rgba(200, 200, 200, 0.2);
            margin-bottom: 20px;
            overflow-x: auto;

            .tab-button {
                display: flex;
                align-items: center;
                gap: 6px;
                padding: 10px 16px;
                border: none;
                background: transparent;
                cursor: pointer;
                color: rgba(0, 0, 0, 0.5);
                font-size: 14px;
                font-weight: 500;
                border-bottom: 2px solid transparent;
                transition: all 0.2s;

                i {
                    font-size: 16px;
                }

                &:hover {
                    color: rgba(0, 0, 0, 0.7);
                }

                &.active {
                    color: rgba(69, 98, 213, 1);
                    border-color: rgba(69, 98, 213, 1);
                }
            }
        }

        .tab-content {
            animation: fadeIn 0.2s ease-in;
        }
    }

    .charts-row {
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: 14px;
        margin-bottom: 20px;

        @media (max-width: 900px) {
            grid-template-columns: 1fr;
        }
    }

    .chart-block {
        background: rgba(255, 255, 255, 1);
        border-radius: 10px;
        padding: 16px 18px;
        box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08);

        .chart-title {
            font-size: 14px;
            font-weight: 600;
            color: rgba(0, 0, 0, 0.7);
            margin-bottom: 12px;
            margin: 0 0 12px 0;
        }

        .chart-container {
            position: relative;
            width: 100%;
        }

        .chart-empty {
            height: 100%;
            display: grid;
            place-items: center;
            opacity: 0.65;
        }
    }

    .recent-block {
        .chart-title {
            font-size: 14px;
            font-weight: 600;
            color: rgba(0, 0, 0, 0.7);
            margin-bottom: 12px;
            margin: 0 0 12px 0;
        }
    }

    .execution-list {
        background: rgba(255, 255, 255, 1);
        border-radius: 10px;
        box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08);
        overflow: hidden;

        .exec-row {
            display: flex;
            align-items: center;
            gap: 10px;
            padding: 10px 16px;
            border-bottom: 1px solid rgba(0, 0, 0, 0.05);

            &:last-child {
                border-bottom: none;
            }

            .exec-status-dot {
                width: 8px;
                height: 8px;
                border-radius: 50%;
                flex-shrink: 0;
            }

            .exec-info {
                flex: 1;
                min-width: 0;

                .exec-id {
                    font-size: 12px;
                    font-weight: 600;
                    color: rgba(0, 0, 0, 0.8);
                    overflow: hidden;
                    text-overflow: ellipsis;
                    white-space: nowrap;
                    font-family: monospace;
                    margin: 0;
                }

                .exec-pipeline {
                    font-size: 11px;
                    color: rgba(0, 0, 0, 0.4);
                    overflow: hidden;
                    text-overflow: ellipsis;
                    white-space: nowrap;
                    margin: 4px 0 0 0;
                }
            }

            .exec-badge {
                font-size: 11px;
                font-weight: 600;
                padding: 2px 8px;
                border-radius: 10px;
                white-space: nowrap;
                flex-shrink: 0;
            }

            .exec-time {
                font-size: 11px;
                color: rgba(0, 0, 0, 0.4);
                white-space: nowrap;
                flex-shrink: 0;
            }
        }
    }

    .metrics-grid {
        display: grid;
        grid-template-columns: repeat(4, 1fr);
        gap: 14px;
        margin-bottom: 20px;

        @media (max-width: 900px) {
            grid-template-columns: repeat(2, 1fr);
        }

        .metric-card {
            background: rgba(255, 255, 255, 1);
            border-radius: 10px;
            padding: 16px 18px;
            box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08);
            text-align: center;

            .metric-label {
                font-size: 12px;
                font-weight: 500;
                color: rgba(0, 0, 0, 0.5);
                margin: 0 0 8px 0;
            }

            .metric-value {
                font-size: 28px;
                font-weight: 700;
                color: rgba(69, 98, 213, 1);
                margin: 0;
            }
        }
    }

    .operators-section {
        .section-title {
            font-size: 16px;
            font-weight: 600;
            color: rgba(0, 0, 0, 0.8);
            margin: 0 0 16px 0;
        }

        .operators-grid {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
            gap: 14px;

            .operator-card {
                background: rgba(255, 255, 255, 1);
                border-radius: 10px;
                padding: 14px;
                box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08);

                .op-header {
                    display: flex;
                    align-items: center;
                    justify-content: space-between;
                    margin-bottom: 10px;
                    gap: 8px;

                    .op-name {
                        font-size: 14px;
                        font-weight: 600;
                        color: rgba(69, 98, 213, 1);
                        margin: 0;
                        flex: 1;
                        overflow: hidden;
                        text-overflow: ellipsis;
                        white-space: nowrap;
                    }

                    .op-type-badge {
                        font-size: 10px;
                        font-weight: 700;
                        padding: 2px 6px;
                        border-radius: 3px;
                        white-space: nowrap;
                        flex-shrink: 0;
                        
                        &.pipeline {
                            background: rgba(100, 200, 255, 0.15);
                            color: rgba(0, 122, 255, 1);
                        }
                        
                        &.operator {
                            background: rgba(52, 199, 89, 0.15);
                            color: rgba(52, 199, 89, 1);
                        }
                        
                        &.unknown {
                            background: rgba(200, 200, 200, 0.15);
                            color: rgba(100, 100, 100, 1);
                        }
                    }
                }

                .op-stat {
                    display: flex;
                    justify-content: space-between;
                    font-size: 12px;
                    padding: 6px 0;
                    color: rgba(0, 0, 0, 0.6);

                    .op-label {
                        font-weight: 500;
                    }
                    .op-value {
                        font-weight: 600;
                    }
                }
            }
        }
    }

    .quality-section {
        .section-title {
            font-size: 16px;
            font-weight: 600;
            color: rgba(0, 0, 0, 0.8);
            margin: 0 0 20px 0;
        }

        .quality-metrics {
            background: rgba(255, 255, 255, 1);
            border-radius: 10px;
            padding: 20px;
            box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08);
            margin-bottom: 16px;

            .quality-item {
                margin-bottom: 20px;

                &:last-child {
                    margin-bottom: 0;
                }

                .quality-label {
                    font-size: 13px;
                    font-weight: 600;
                    color: rgba(0, 0, 0, 0.7);
                    margin: 0 0 8px 0;
                }

                .quality-bar {
                    height: 12px;
                    background: rgba(240, 240, 240, 1);
                    border-radius: 6px;
                    overflow: hidden;
                    margin-bottom: 4px;

                    .quality-fill {
                        height: 100%;
                        transition: width 0.3s ease;
                    }
                }

                .quality-percent {
                    font-size: 12px;
                    color: rgba(0, 0, 0, 0.5);
                    text-align: right;
                    margin: 0;
                }
            }
        }

        .quality-details {
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 12px;

            @media (max-width: 900px) {
                grid-template-columns: repeat(2, 1fr);
            }

            .detail-item {
                background: rgba(255, 255, 255, 1);
                border-radius: 8px;
                padding: 12px;
                box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08);
                display: flex;
                justify-content: space-between;
                align-items: center;

                .detail-label {
                    font-size: 12px;
                    color: rgba(0, 0, 0, 0.5);
                    font-weight: 500;
                }

                .detail-value {
                    font-size: 18px;
                    font-weight: 700;
                    color: rgba(69, 98, 213, 1);
                }
            }
        }
    }

    .empty-block {
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        padding: 60px 20px;
        gap: 10px;

        &.small {
            padding: 20px;
        }

        .empty-icon {
            font-size: 36px;
            color: rgba(120, 120, 120, 0.4);
            animation: spin 1s linear infinite;

            &.small-icon {
                font-size: 22px;
                animation: none;
            }
        }

        .empty-title {
            font-size: 15px;
            color: rgba(120, 120, 120, 0.6);
            margin: 0;
        }
    }
}

@keyframes spin {
    from { transform: rotate(0deg); }
    to { transform: rotate(360deg); }
}

@keyframes fadeIn {
    from {
        opacity: 0;
        transform: translateY(-5px);
    }
    to {
        opacity: 1;
        transform: translateY(0);
    }
}
</style>
