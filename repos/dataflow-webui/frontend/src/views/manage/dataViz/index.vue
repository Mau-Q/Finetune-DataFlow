<template>
    <div class="df-dataviz-container" :class="[{ dark: theme === 'dark' }]">
        <div class="major-container">
            <header class="title-block">
                <div class="title-copy">
                    <span class="eyebrow">DATA EXPLORER</span>
                    <h1 class="main-title">{{ local('Data Visualization') }}</h1>
                    <p class="sub-title">选择数据集，快速检查字段类型、缺失、分布与样本内容</p>
                </div>
                <div v-if="previewData.length && !loading" class="header-actions">
                    <button class="ghost-btn" type="button" @click="loadDatasetPreview">
                        <i class="ms-Icon ms-Icon--Refresh"></i>
                        刷新
                    </button>
                    <button class="primary-btn" type="button" @click="exportData">
                        <i class="ms-Icon ms-Icon--Download"></i>
                        导出 CSV
                    </button>
                </div>
            </header>

            <div class="content-block">
                <div v-if="error" class="alert-card" role="alert">
                    <i class="ms-Icon ms-Icon--Warning"></i>
                    <span>{{ error }}</span>
                    <button type="button" @click="selectedDataset.key ? loadDatasetPreview() : loadDatasets()">重试</button>
                </div>

                <section class="control-card">
                    <div class="control-grid">
                        <div class="control-field control-field-wide">
                            <label>数据集</label>
                            <native-select v-model="selectedDataset.key" :theme="theme" label="选择数据集" placeholder="请选择数据集" :options="datasetOptions" @update:modelValue="handleDatasetChange" />
                        </div>
                        <div class="control-field">
                            <label>预览条数</label>
                            <native-select v-model="rowCount" :theme="theme" label="预览条数" :options="rowOptions" />
                        </div>
                        <div class="control-field control-field-action">
                            <label>&nbsp;</label>
                            <button class="primary-btn load-btn" type="button" :disabled="!selectedDataset.key || loading" @click="loadDatasetPreview">
                                <i class="ms-Icon" :class="loading ? 'ms-Icon--ProgressRingDots' : 'ms-Icon--Play'"></i>
                                {{ loading ? local('Loading...') : '加载数据' }}
                            </button>
                        </div>
                    </div>
                    <div class="control-footer">
                        <span class="status-dot" :class="{ active: previewData.length }"></span>
                        <span v-if="previewData.length">已加载 {{ previewData.length }} 行 × {{ columns.length }} 列</span>
                        <span v-else>选择数据集后加载预览</span>
                        <span class="hint">统计与图表仅基于当前预览样本，每次最多 100 条</span>
                    </div>
                </section>

                <div v-if="loading" class="loading-container">
                    <i class="ms-Icon ms-Icon--ProgressRingDots"></i>
                    <p>{{ local('Loading dataset...') }}</p>
                </div>

                <template v-else-if="previewData.length">
                    <section class="overview-grid">
                        <article v-for="card in overviewCards" :key="card.label" class="overview-card">
                            <span class="overview-icon"><i class="ms-Icon" :class="card.icon"></i></span>
                            <div class="overview-copy">
                                <p class="overview-label">{{ card.label }}</p>
                                <p class="overview-value">{{ card.value }}</p>
                                <p class="overview-hint">{{ card.hint }}</p>
                            </div>
                        </article>
                    </section>

                    <section class="explorer-card">
                        <div class="explorer-head">
                            <div class="view-tabs">
                                <button v-for="tab in viewTabs" :key="tab.key" type="button" class="view-tab" :class="{ active: viewType.key === tab.key }" @click="selectView(tab.key)">
                                    <i class="ms-Icon" :class="tab.icon"></i>
                                    {{ tab.label }}
                                </button>
                            </div>
                            <span class="explorer-meta">{{ previewData.length }} 行 · {{ columns.length }} 列</span>
                        </div>

                        <div v-if="viewType.key === 'table'" class="table-panel">
                            <div class="table-toolbar">
                                <div class="search-box">
                                    <i class="ms-Icon ms-Icon--Search"></i>
                                    <input v-model.trim="searchQuery" type="search" placeholder="搜索当前预览的所有字段..." />
                                    <button v-if="searchQuery" type="button" class="search-clear" @click="searchQuery = ''">×</button>
                                </div>
                                <div class="table-toolbar-right">
                                    <label v-if="isGeneratedDataset" class="field-toggle">
                                        <input v-model="showAllColumns" type="checkbox" />
                                        显示全部字段
                                    </label>
                                    <span v-if="isGeneratedDataset && !showAllColumns && hiddenColumnCount" class="hidden-fields">已隐藏 {{ hiddenColumnCount }} 个中间字段</span>
                                    <span class="table-count">
                                        {{ tableColumns.length }} / {{ columns.length }} 列
                                        <template v-if="searchQuery"> · 匹配 {{ displayRows.length }} 行</template>
                                        <template v-else> · {{ previewData.length }} 行</template>
                                    </span>
                                </div>
                            </div>

                            <div class="table-container">
                                <table class="data-table" :class="[{ dark: theme === 'dark' }]">
                                    <thead>
                                        <tr>
                                            <th class="row-index">#</th>
                                            <th v-for="col in tableColumns" :key="col" class="sortable-header" @click="toggleSort(col)">
                                                <div class="th-inner">
                                                    <span class="th-name">{{ col }}</span>
                                                    <span class="type-pill">{{ getColumnType(col) }}</span>
                                                    <span class="sort-icon">{{ sortIndicator(col) }}</span>
                                                </div>
                                            </th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        <tr v-for="(row, rowIdx) in displayRows" :key="rowIdx" :class="{ 'alt-row': rowIdx % 2 === 1 }">
                                            <td class="row-index">{{ rowIdx + 1 }}</td>
                                            <td v-for="col in tableColumns" :key="col" :title="fullCellValue(row[col])">
                                                <span class="cell-text">{{ formatCellValue(row[col]) }}</span>
                                                <button v-if="isLongCell(row[col])" type="button" class="cell-expand" @click.stop="openCell(row, col)">展开</button>
                                            </td>
                                        </tr>
                                        <tr v-if="!displayRows.length">
                                            <td :colspan="tableColumns.length + 1" class="no-match">没有匹配当前搜索条件的行</td>
                                        </tr>
                                    </tbody>
                                </table>
                            </div>

                            <div v-if="expandedCell" class="cell-detail">
                                <div class="cell-detail-head">
                                    <span>{{ expandedCell.column }}</span>
                                    <button type="button" @click="expandedCell = null">关闭</button>
                                </div>
                                <pre>{{ expandedCell.value }}</pre>
                            </div>
                        </div>

                        <div v-else-if="viewType.key === 'distribution'" class="analysis-panel">
                            <div class="panel-toolbar">
                                <div>
                                    <h3>值分布</h3>
                                    <p>查看选定列在预览样本中的频次</p>
                                </div>
                                <div class="inline-control">
                                    <label>列</label>
                                    <select v-model="selectedColumn" class="column-select" :class="[{ dark: theme === 'dark' }]">
                                        <option v-for="col in columns" :key="col" :value="col">{{ col }}</option>
                                    </select>
                                </div>
                            </div>
                            <div class="panel-kpis">
                                <div><span>唯一值</span><strong>{{ selectedColumnProfile ? selectedColumnProfile.unique : 0 }}</strong></div>
                                <div><span>缺失</span><strong>{{ selectedColumnProfile ? selectedColumnProfile.missing : 0 }}</strong></div>
                                <div><span>最多值</span><strong class="truncate">{{ selectedColumnProfile ? selectedColumnProfile.topValue : '-' }}</strong></div>
                            </div>
                            <div class="chart-container">
                                <canvas ref="chartCanvas"></canvas>
                            </div>
                        </div>

                        <div v-else-if="viewType.key === 'statistics'" class="analysis-panel">
                            <div class="panel-toolbar">
                                <div>
                                    <h3>字段统计</h3>
                                    <p>类型、缺失、唯一值与数值范围</p>
                                </div>
                            </div>
                            <div class="stats-grid">
                                <div class="stat-card">
                                    <p class="stat-label">{{ local('Total Rows') }}</p>
                                    <p class="stat-value">{{ previewData.length }}</p>
                                </div>
                                <div class="stat-card">
                                    <p class="stat-label">{{ local('Total Columns') }}</p>
                                    <p class="stat-value">{{ columns.length }}</p>
                                </div>
                                <div class="stat-card">
                                    <p class="stat-label">缺失率</p>
                                    <p class="stat-value">{{ missingRate }}%</p>
                                </div>
                                <div class="stat-card">
                                    <p class="stat-label">{{ local('Data Types') }}</p>
                                    <p class="stat-value">{{ uniqueDataTypes }}</p>
                                </div>
                            </div>

                            <div class="columns-grid">
                                <article v-for="profile in columnProfiles" :key="profile.name" class="column-card">
                                    <div class="column-card-head">
                                        <span class="column-name">{{ profile.name }}</span>
                                        <span class="type-pill">{{ profile.type }}</span>
                                    </div>
                                    <div class="column-meta">
                                        <span>{{ profile.unique }} 个唯一值</span>
                                        <span>{{ profile.missing }} 缺失 · {{ profile.missingRate }}%</span>
                                    </div>
                                    <div class="missing-track">
                                        <span :style="{ width: Math.min(100, profile.missingRate) + '%' }"></span>
                                    </div>
                                    <div v-if="profile.numeric" class="column-facts">
                                        min {{ profile.min }} · max {{ profile.max }} · avg {{ profile.avg }}
                                    </div>
                                </article>
                            </div>
                        </div>

                        <div v-else class="analysis-panel">
                            <div class="panel-toolbar">
                                <div>
                                    <h3>缺失值分析</h3>
                                    <p>按缺失数量从高到低排列</p>
                                </div>
                            </div>
                            <div class="null-chart-container">
                                <canvas ref="nullChartCanvas"></canvas>
                            </div>
                            <div class="missing-list">
                                <div v-for="profile in columnsByMissing" :key="profile.name" class="missing-row">
                                    <span class="missing-col">{{ profile.name }}</span>
                                    <div class="missing-track">
                                        <span :style="{ width: Math.min(100, profile.missingRate) + '%' }"></span>
                                    </div>
                                    <span class="missing-count">{{ profile.missing }} / {{ previewData.length }}</span>
                                    <span class="missing-percent">{{ profile.missingRate }}%</span>
                                </div>
                            </div>
                        </div>
                    </section>
                </template>

                <div v-else class="empty-state">
                    <i class="ms-Icon ms-Icon--BarChart4"></i>
                    <h3>还没有加载数据</h3>
                    <p>选择数据集并加载预览，即可查看表格、分布、字段统计与缺失值。</p>
                </div>
            </div>
        </div>
    </div>
</template>

<script>
import axios from 'axios'
import { markRaw } from 'vue'
import NativeSelect from '@/components/manage/forms/NativeSelect.vue'
import { mapState } from 'pinia'
import { useAppConfig } from '@/stores/appConfig'
import { useTheme } from '@/stores/theme'
import {
    Chart,
    BarController,
    BarElement,
    CategoryScale,
    LinearScale,
    Tooltip,
    Legend
} from 'chart.js'

Chart.register(BarController, BarElement, CategoryScale, LinearScale, Tooltip, Legend)

export default {
    components:{NativeSelect},
    data() {
        return {
            datasets: [], pageActive:true, error:'', previewVersion:0,
            selectedDataset: {},
            selectedColumn: '',
            previewData: [],
            loading: false,
            rowCount: 10, handledDatasetKey:'',
            rowOptions:[10,20,50,100].map(value=>({value,label:`${value} 条`})),
            viewTabs:[
                {key:'table',label:'表格',icon:'ms-Icon--Table'},
                {key:'distribution',label:'值分布',icon:'ms-Icon--BarChart4'},
                {key:'statistics',label:'字段统计',icon:'ms-Icon--NumberField'},
                {key:'nulls',label:'缺失值',icon:'ms-Icon--StatusCircleErrorX'}
            ],
            viewType: { key: 'table', text: 'Table' },
            searchQuery: '',
            sortKey: '',
            sortDir: 'asc',
            expandedCell: null,
            showAllColumns: false,
            chartInstance: null,
            nullChartInstance: null,
            columns: [],
            nullCounts: {}
        }
    },
    computed: {
        ...mapState(useAppConfig, ['local']),
        ...mapState(useTheme, ['theme']),
        datasetOptions() {
            return this.datasets.map(ds => ({
                value: ds.id,
                label: `${ds.generated ? '生成' : '原始'} · ${ds.name || ds.id} (${ds.num_samples || 0} 条)`
            }))
        },
        uniqueDataTypes() {
            const types = new Set()
            this.columns.forEach(col => {
                types.add(this.getColumnType(col))
            })
            return types.size
        },
        totalMissing() {
            return Object.values(this.nullCounts).reduce((sum, value) => sum + Number(value || 0), 0)
        },
        missingRate() {
            const total = this.previewData.length * this.columns.length
            return total ? ((this.totalMissing / total) * 100).toFixed(1) : '0.0'
        },
        overviewCards() {
            return [
                { label: '预览行数', value: this.previewData.length, hint: '最多 100 条', icon: 'ms-Icon--Table' },
                { label: '字段数量', value: this.columns.length, hint: `${this.uniqueDataTypes} 种类型`, icon: 'ms-Icon--ColumnOptions' },
                { label: '缺失值', value: this.totalMissing, hint: `${this.missingRate}% 缺失率`, icon: 'ms-Icon--StatusCircleErrorX' },
                { label: '近似内存', value: this.formatBytes(this.estimateMemoryUsage()), hint: '按预览样本估算', icon: 'ms-Icon--Memory' }
            ]
        },
        displayRows() {
            let rows = this.previewData
            const query = this.searchQuery.trim().toLowerCase()
            if (query) {
                rows = rows.filter(row => Object.values(row).some(value => this.stableValue(value).toLowerCase().includes(query)))
            }
            if (this.sortKey) {
                const direction = this.sortDir === 'asc' ? 1 : -1
                rows = [...rows].sort((left, right) => this.compareValues(left[this.sortKey], right[this.sortKey]) * direction)
            }
            return rows
        },
        columnProfiles() {
            return this.columns.map(col => {
                const values = this.previewData.map(row => row[col])
                const missing = values.filter(value => value === null || value === undefined || value === '').length
                const type = this.getColumnType(col)
                const nonEmpty = values.filter(value => value !== null && value !== undefined && value !== '')
                const unique = new Set(nonEmpty.map(value => this.stableValue(value))).size
                const numbers = values
                    .map(value => typeof value === 'number' ? value : Number(value))
                    .filter(value => Number.isFinite(value))
                const numeric = type === 'number' && numbers.length > 0
                const topValue = this.topValue(col)
                return {
                    name: col,
                    type,
                    missing,
                    missingRate: this.previewData.length ? ((missing / this.previewData.length) * 100).toFixed(1) : '0.0',
                    unique,
                    numeric,
                    min: numeric ? Math.min(...numbers) : '',
                    max: numeric ? Math.max(...numbers) : '',
                    avg: numeric ? (numbers.reduce((sum, value) => sum + value, 0) / numbers.length).toFixed(2) : '',
                    topValue
                }
            })
        },
        columnsByMissing() {
            return [...this.columnProfiles].sort((left, right) => right.missing - left.missing)
        },
        selectedColumnProfile() {
            return this.columnProfiles.find(profile => profile.name === this.selectedColumn) || null
        },
        isGeneratedDataset() {
            const key = this.selectedDataset?.key || ''
            if (!key) return false
            if (key.startsWith('draft:')) return true
            return Boolean(this.datasets.find(dataset => dataset.id === key && dataset.generated))
        },
        tableColumns() {
            if (!this.isGeneratedDataset || this.showAllColumns) return this.columns
            const has = (...names) => names.every(name => this.columns.includes(name))
            if (has('instruction', 'input', 'output')) {
                return ['instruction', 'input', 'output']
            }
            if (has('scenario_id', 'scenario', 'tasks')) {
                return ['scenario_id', 'scenario', 'background', 'complexity', 'tasks', 'rubric', 'evidence_quotes', 'paper_ids']
                    .filter(name => this.columns.includes(name))
            }
            if (has('question_type', 'question')) {
                return ['question_type', 'question', 'options', 'answer', 'explanation', 'difficulty', 'evidence_quote', 'paper_id', 'page_number']
                    .filter(name => this.columns.includes(name))
            }
            const priority = [
                'id', 'name', 'status', 'instruction', 'input', 'output',
                'question_type', 'question', 'options', 'answer', 'explanation',
                'scenario_id', 'scenario', 'background', 'complexity', 'tasks', 'rubric',
                'evidence_quote', 'evidence_quotes', 'difficulty', 'paper_id', 'title',
                'page_number', 'section', 'created_at', 'updated_at'
            ]
            const selected = priority.filter(name => this.columns.includes(name))
            return selected.length >= 3 ? selected : this.columns.slice(0, 8)
        },
        hiddenColumnCount() {
            return Math.max(0, this.columns.length - this.tableColumns.length)
        }
    },
    watch: {
        selectedColumn() {
            this.$nextTick(() => {
                if (this.viewType.key === 'distribution') {
                    this.renderDistributionChart()
                }
            })
        },
        theme() {
            this.$nextTick(() => {
                if (this.viewType.key === 'distribution') {
                    this.renderDistributionChart()
                }
                if (this.viewType.key === 'nulls') {
                    this.renderNullChart()
                }
            })
        }
    },
    mounted() {
        this.loadDatasets()
    },
    activated(){this.pageActive=true;this.$nextTick(this.handleViewTypeChange)},
    deactivated(){this.pageActive=false;this.previewVersion++;this.loading=false;this.destroyCharts()},
    beforeUnmount(){this.previewVersion++;this.destroyCharts()},
    methods: {
        selectView(key) {
            if (this.viewType.key === key) return
            this.viewType.key = key
            this.handleViewTypeChange()
        },
        toggleSort(col) {
            if (this.sortKey === col) {
                this.sortDir = this.sortDir === 'asc' ? 'desc' : 'asc'
            } else {
                this.sortKey = col
                this.sortDir = 'asc'
            }
        },
        sortIndicator(col) {
            if (this.sortKey !== col) return '↕'
            return this.sortDir === 'asc' ? '↑' : '↓'
        },
        compareValues(left, right) {
            if (left === null || left === undefined) return 1
            if (right === null || right === undefined) return -1
            const leftNumber = typeof left === 'number' ? left : Number(left)
            const rightNumber = typeof right === 'number' ? right : Number(right)
            if (Number.isFinite(leftNumber) && Number.isFinite(rightNumber)) {
                return leftNumber - rightNumber
            }
            return this.stableValue(left).localeCompare(this.stableValue(right), 'zh-Hans-CN')
        },
        stableValue(value) {
            if (value === null || value === undefined) return ''
            if (typeof value === 'object') {
                try {
                    return JSON.stringify(value)
                } catch (error) {
                    return String(value)
                }
            }
            return String(value)
        },
        topValue(col) {
            const frequency = {}
            this.previewData.forEach(row => {
                const value = this.stableValue(row[col]) || '(空)'
                const key = value.length > 32 ? value.slice(0, 32) + '…' : value
                frequency[key] = (frequency[key] || 0) + 1
            })
            const sorted = Object.entries(frequency).sort((left, right) => right[1] - left[1])
            return sorted[0] ? `${sorted[0][0]} (${sorted[0][1]})` : '-'
        },
        fullCellValue(value) {
            return this.stableValue(value)
        },
        isLongCell(value) {
            return this.fullCellValue(value).length > 80
        },
        openCell(row, col) {
            this.expandedCell = { column: col, value: this.fullCellValue(row[col]) }
        },
        destroyCharts(){this.chartInstance?.destroy();this.nullChartInstance?.destroy();this.chartInstance=null;this.nullChartInstance=null},
        async loadDatasets() {
            this.error=''
            try {
                const [sources, drafts]=await Promise.all([this.$api.datasets.list_datasets(),axios.get('/api/v1/library/drafts?visible_only=true')])
                if(sources.code!==200 || !drafts.data.success)throw new Error(sources.message || drafts.data.message || '列表加载失败')
                this.datasets=[...(sources.data || []).filter(d=>d.is_visible!==false),...drafts.data.data.map(d=>({...d,id:`draft:${d.id}`,generated:true,num_samples:d.row_count}))]
            }catch(error){this.error=error.response?.data?.message || error.message || '数据集加载失败'}
        },
        handleDatasetChange() {
            const key=this.selectedDataset?.key || ''
            if(key===this.handledDatasetKey)return
            this.handledDatasetKey=key
            this.destroyCharts()
            this.previewVersion++; this.loading=false;this.error=''
            this.previewData = []
            this.columns = []
            this.selectedColumn = ''
            this.nullCounts = {}
            this.searchQuery = ''
            this.sortKey = ''
            this.sortDir = 'asc'
            this.expandedCell = null
            this.showAllColumns = false
        },
        handleViewTypeChange() {
            this.destroyCharts()
            this.$nextTick(() => {
                if(!this.pageActive)return
                if (this.viewType.key === 'distribution') {
                    this.renderDistributionChart()
                } else if (this.viewType.key === 'nulls') {
                    this.renderNullChart()
                }
            })
        },
        async loadDatasetPreview() {
            const key=this.selectedDataset?.key
            if(!key || this.loading)return
            const version=++this.previewVersion
            this.loading=true;this.error='';this.previewData=[]
            try {
                let rows
                if(key.startsWith('draft:')){
                    const response=await axios.get(`/api/v1/library/drafts/${encodeURIComponent(key.slice(6))}?offset=0&limit=${Math.min(100,Math.max(1,this.rowCount))}`)
                    if(!response.data.success)throw new Error(response.data.message)
                    rows=response.data.data.rows
                }else{
                    const response=await this.$api.datasets.get_dataset_preview(key,this.rowCount)
                    if(response.code!==200)throw new Error(response.message)
                    rows=response.data
                }
                if(version!==this.previewVersion)return
                this.previewData=Array.isArray(rows)?rows:[]
                this.columns=Object.keys(this.previewData[0] || {})
                this.selectedColumn=this.columns[0] || ''
                this.calculateNullCounts();this.handleViewTypeChange()
                if(!this.previewData.length)this.error='当前数据集没有可预览的样本。'
            }catch(error){if(version===this.previewVersion)this.error=error.response?.data?.message || error.message || '预览加载失败，请重试'}
            finally{if(version===this.previewVersion)this.loading=false}
        },
        calculateNullCounts() {
            this.nullCounts = {}
            this.columns.forEach(col => {
                let count = 0
                this.previewData.forEach(row => {
                    if (row[col] === null || row[col] === undefined || row[col] === '') {
                        count++
                    }
                })
                this.nullCounts[col] = count
            })
        },
        renderDistributionChart() {
            if (!this.pageActive || !this.$refs.chartCanvas || !this.selectedColumn || !this.previewData.length) return
            
            this.chartInstance?.destroy()
            
            const freq = {}
            this.previewData.forEach(row => {
                const raw = row[this.selectedColumn]
                const val = raw === null || raw === undefined
                    ? '(null)'
                    : typeof raw === 'object'
                        ? JSON.stringify(raw)
                        : String(raw)
                const key = val.length > 40 ? val.slice(0, 40) + '…' : val
                freq[key] = (freq[key] || 0) + 1
            })
            
            const sorted = Object.entries(freq)
                .sort((a, b) => b[1] - a[1])
                .slice(0, 15)
            
            const labels = sorted.map(([k]) => k)
            const values = sorted.map(([, v]) => v)
            
            const isDark = this.theme === 'dark'
            const gridColor = isDark
                ? 'rgba(200, 200, 200, 0.1)'
                : 'rgba(120, 120, 120, 0.1)'
            const tickColor = isDark ? 'rgba(245, 245, 245, 0.85)' : 'rgba(0, 0, 0, 0.7)'
            
            this.chartInstance = markRaw(new Chart(this.$refs.chartCanvas, {
                type: 'bar',
                data: {
                    labels,
                    datasets: [{
                        label: this.local('Frequency'),
                        data: values,
                        backgroundColor: labels.map(
                            (_, i) => `hsla(${(i * 47) % 360}, 70%, 55%, 0.7)`
                        ),
                        borderColor: labels.map(
                            (_, i) => `hsla(${(i * 47) % 360}, 70%, 45%, 0.9)`
                        ),
                        borderWidth: 1,
                        borderRadius: 4,
                        barThickness: 24
                    }]
                },
                options: {
                    indexAxis: 'y',
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: { display: true },
                        tooltip: {
                            callbacks: {
                                label: (ctx) => ` Count: ${ctx.parsed.x}`
                            }
                        }
                    },
                    scales: {
                        x: {
                            beginAtZero: true,
                            grid: { color: gridColor },
                            ticks: { color: tickColor, precision: 0 }
                        },
                        y: {
                            grid: { display: false },
                            ticks: {
                                color: tickColor,
                                callback(value) {
                                    const label = this.getLabelForValue(value)
                                    return label.length > 25 ? label.slice(0, 25) + '…' : label
                                }
                            }
                        }
                    }
                }
            }))
        },
        renderNullChart() {
            if (!this.pageActive || !this.$refs.nullChartCanvas || !this.columns.length) return
            
            this.nullChartInstance?.destroy()
            
            const labels = this.columns
            const data = labels.map(col => this.nullCounts[col] || 0)
            
            const isDark = this.theme === 'dark'
            const gridColor = isDark
                ? 'rgba(200, 200, 200, 0.1)'
                : 'rgba(120, 120, 120, 0.1)'
            const tickColor = isDark ? 'rgba(245, 245, 245, 0.85)' : 'rgba(0, 0, 0, 0.7)'
            
            this.nullChartInstance = markRaw(new Chart(this.$refs.nullChartCanvas, {
                type: 'bar',
                data: {
                    labels,
                    datasets: [{
                        label: this.local('Missing Values'),
                        data,
                        backgroundColor: 'rgba(191, 95, 95, 0.7)',
                        borderColor: 'rgba(191, 95, 95, 0.9)',
                        borderWidth: 1,
                        borderRadius: 4
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    indexAxis: 'x',
                    plugins: {
                        legend: { display: true }
                    },
                    scales: {
                        y: {
                            beginAtZero: true,
                            grid: { color: gridColor },
                            ticks: { color: tickColor, precision: 0 }
                        },
                        x: {
                            grid: { display: false },
                            ticks: {
                                color: tickColor
                            }
                        }
                    }
                }
            }))
        },
        getColumnType(col) {
            if (!this.previewData.length) return 'unknown'
            for (const row of this.previewData) {
                const value = row[col]
                if (value === null || value === undefined || value === '') continue
                if (typeof value === 'number') return 'number'
                if (typeof value === 'boolean') return 'boolean'
                if (Array.isArray(value)) return 'array'
                if (typeof value === 'object') return 'object'
                return 'string'
            }
            return 'null'
        },
        countMissingValues(col) {
            return this.nullCounts[col] || 0
        },
        getColumnStats(col) {
            const type = this.getColumnType(col)
            
            if (type === 'number') {
                const values = this.previewData
                    .map(row => row[col])
                    .filter(v => v !== null && v !== undefined)
                    .map(v => Number(v))
                
                if (values.length) {
                    const min = Math.min(...values)
                    const max = Math.max(...values)
                    const avg = (values.reduce((a, b) => a + b, 0) / values.length).toFixed(2)
                    return `min: ${min}, max: ${max}, avg: ${avg}`
                }
            }
            
            return null
        },
        formatCellValue(value) {
            if (value === null || value === undefined) return '(null)'
            let text = this.stableValue(value).replace(/\s+/g, ' ').trim()
            if (!text) return '(空)'
            if (text.length > 80) text = text.slice(0, 80) + '…'
            return text
        },
        formatBytes(bytes) {
            if (bytes === 0) return '0 B'
            const k = 1024
            const sizes = ['B', 'KB', 'MB', 'GB']
            const i = Math.floor(Math.log(bytes) / Math.log(k))
            return Math.round((bytes / Math.pow(k, i)) * 100) / 100 + ' ' + sizes[i]
        },
        estimateMemoryUsage() {
            let total = 0
            this.previewData.forEach(row => {
                Object.values(row).forEach(val => {
                    if (typeof val === 'string') {
                        total += val.length * 2
                    } else if (typeof val === 'number') {
                        total += 8
                    } else if (typeof val === 'boolean') {
                        total += 4
                    } else if (val !== null && val !== undefined) {
                        total += JSON.stringify(val).length
                    }
                })
            })
            return total
        },
        exportData() {
            if (!this.previewData.length) return
            const escapeCell = (value) => {
                const text = value === null || value === undefined ? '' : this.stableValue(value)
                const safe = /^[=+\-@]/.test(text) ? `'${text}` : text
                return `"${safe.replace(/"/g, '""')}"`
            }
            const csv = [
                this.columns.map(escapeCell).join(','),
                ...this.previewData.map(row => this.columns.map(col => escapeCell(row[col])).join(','))
            ].join('\n')

            const blob = new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8;' })
            const url = window.URL.createObjectURL(blob)
            const a = document.createElement('a')
            a.href = url
            a.download = `${this.selectedDataset.key}_preview.csv`
            a.click()
            window.URL.revokeObjectURL(url)
        }
    }
}
</script>

<style lang="scss" scoped>
.df-dataviz-container {
    position: relative;
    width: auto;
    height: 100%;
    min-width: 0;
    min-height: 0;
    flex: 1 1 0;
    box-sizing: border-box;
    background: rgba(250, 250, 250, 1);
    display: flex;
    flex-direction: column;
    overflow: hidden;

    &.dark {
        background: rgba(36, 36, 36, 1);

        .major-container {
            .title-block {
                .main-title {
                    color: whitesmoke;
                }
                .sub-title {
                    color: rgba(180, 180, 180, 1);
                }
            }

            .content-block {
                .selector-section {
                    background: rgba(45, 45, 45, 1);
                    border-color: rgba(70, 70, 70, 1);

                    .selector-label {
                        color: rgba(200, 200, 200, 1);
                    }
                }

                .loading-container {
                    color: rgba(200, 200, 200, 1);
                }

                .empty-state {
                    color: rgba(150, 150, 150, 1);
                }

                .view-section {
                    .section-header {
                        .section-title {
                            color: whitesmoke;
                        }
                        .data-info {
                            color: rgba(150, 150, 150, 1);
                        }
                    }

                    .table-container {
                        .data-table {
                            &.dark {
                                background: rgba(40, 40, 40, 1);
                                border-color: rgba(70, 70, 70, 1);

                                thead tr {
                                    background: rgba(50, 50, 50, 1);
                                    border-color: rgba(70, 70, 70, 1);

                                    th {
                                        color: rgba(200, 200, 200, 1);
                                    }
                                }

                                tbody tr {
                                    border-color: rgba(70, 70, 70, 1);
                                    td {
                                        color: rgba(200, 200, 200, 1);
                                    }
                                    &.alt-row {
                                        background: rgba(45, 45, 45, 1);
                                    }
                                    &:hover {
                                        background: rgba(55, 55, 55, 1);
                                    }
                                }
                            }
                        }
                    }

                    .column-select {
                        background: rgba(40, 40, 40, 1);
                        color: rgba(200, 200, 200, 1);
                        border-color: rgba(70, 70, 70, 1);
                    }

                    .stats-grid {
                        .stat-card {
                            &.dark {
                                background: rgba(50, 50, 50, 1);
                                border-color: rgba(70, 70, 70, 1);

                                .stat-label {
                                    color: rgba(150, 150, 150, 1);
                                }
                                .stat-value {
                                    color: rgba(100, 200, 255, 1);
                                }
                            }
                        }
                    }

                    .columns-stats {
                        .columns-title {
                            color: whitesmoke;
                        }

                        .column-stat {
                            background: rgba(50, 50, 50, 1);
                            border-color: rgba(70, 70, 70, 1);

                            .col-name {
                                color: rgba(100, 200, 255, 1);
                            }
                            .col-type {
                                color: rgba(150, 150, 150, 1);
                            }
                            .stat-badge {
                                color: rgba(200, 200, 200, 1);
                                background: rgba(60, 60, 60, 1);
                            }
                        }
                    }

                    .null-details {
                        .null-detail-row {
                            .col-name {
                                color: rgba(200, 200, 200, 1);
                            }
                            .null-count {
                                color: rgba(150, 150, 150, 1);
                            }
                            .null-percent {
                                color: rgba(150, 150, 150, 1);
                            }
                            .null-bar {
                                background: rgba(60, 60, 60, 1);
                                .null-fill {
                                    background: rgba(191, 95, 95, 0.8);
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    .major-container {
        position: relative;
        width: 100%;
        height: 100%;
        box-sizing: border-box;
        display: flex;
        flex-direction: column;
        overflow: hidden;

        .title-block {
            position: relative;
            width: 100%;
            padding: 25px 30px;
            box-sizing: border-box;
            border-bottom: 1px solid rgba(200, 200, 200, 0.3);

            .main-title {
                margin: 0 0 5px 0;
                font-size: 28px;
                font-weight: 600;
                color: rgba(0, 0, 0, 1);
            }

            .sub-title {
                margin: 0;
                font-size: 14px;
                color: rgba(120, 120, 120, 1);
            }
        }

        .content-block {
            position: relative;
            width: 100%;
            flex: 1;
            box-sizing: border-box;
            padding: 20px 30px;
            overflow-y: auto;
            overflow-x: hidden;

            .selector-section {
                position: relative;
                background: rgba(245, 245, 245, 1);
                border: 1px solid rgba(200, 200, 200, 0.3);
                border-radius: 8px;
                padding: 20px;
                margin-bottom: 20px;
                box-sizing: border-box;

                .selector-row {
                    display: grid;
                    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
                    gap: 15px;
                    margin-bottom: 15px;

                    .selector-item {
                        display: flex;
                        flex-direction: column;

                        .selector-label {
                            font-size: 13px;
                            font-weight: 500;
                            color: rgba(100, 100, 100, 1);
                            margin-bottom: 8px;
                        }
                    }
                }

                .selector-actions {
                    display: flex;
                    gap: 10px;
                    padding-top: 10px;
                    border-top: 1px solid rgba(200, 200, 200, 0.2);
                }
            }

            .loading-container {
                display: flex;
                flex-direction: column;
                align-items: center;
                justify-content: center;
                padding: 60px 20px;
                color: rgba(120, 120, 120, 1);

                i {
                    font-size: 48px;
                    margin-bottom: 15px;
                    animation: spin 1s linear infinite;
                }

                p {
                    font-size: 16px;
                    margin: 0;
                }
            }

            .empty-state {
                display: flex;
                flex-direction: column;
                align-items: center;
                justify-content: center;
                padding: 100px 20px;
                color: rgba(120, 120, 120, 1);
                text-align: center;

                i {
                    font-size: 64px;
                    margin-bottom: 15px;
                }

                p {
                    font-size: 16px;
                    margin: 0;
                }
            }

            .view-section {
                margin-bottom: 20px;
                background: rgba(248, 248, 248, 1);
                border: 1px solid rgba(200, 200, 200, 0.3);
                border-radius: 8px;
                padding: 20px;
                box-sizing: border-box;

                .section-header {
                    display: flex;
                    align-items: center;
                    justify-content: space-between;
                    margin-bottom: 15px;
                    padding-bottom: 10px;
                    border-bottom: 1px solid rgba(200, 200, 200, 0.2);

                    .section-title {
                        margin: 0;
                        font-size: 18px;
                        font-weight: 600;
                        color: rgba(0, 0, 0, 1);
                    }

                    .data-info {
                        font-size: 13px;
                        color: rgba(120, 120, 120, 1);
                    }

                    .column-selector {
                        display: flex;
                        align-items: center;
                        gap: 10px;

                        .label {
                            font-size: 13px;
                            color: rgba(100, 100, 100, 1);
                            font-weight: 500;
                        }

                        .column-select {
                            padding: 6px 10px;
                            border: 1px solid rgba(200, 200, 200, 0.3);
                            border-radius: 4px;
                            font-size: 13px;
                            background: white;
                            color: rgba(0, 0, 0, 1);
                            cursor: pointer;

                            &:focus {
                                outline: none;
                                border-color: rgba(69, 98, 213, 0.5);
                            }
                        }
                    }
                }

                .table-container {
                    width: 100%;
                    overflow-x: auto;

                    .data-table {
                        width: 100%;
                        border-collapse: collapse;
                        font-size: 13px;
                        background: white;
                        border: 1px solid rgba(200, 200, 200, 0.3);

                        thead tr {
                            background: rgba(245, 245, 245, 1);
                            border-bottom: 1px solid rgba(200, 200, 200, 0.3);

                            th {
                                padding: 12px 10px;
                                text-align: left;
                                font-weight: 600;
                                color: rgba(0, 0, 0, 1);
                                white-space: nowrap;
                            }
                        }

                        tbody tr {
                            border-bottom: 1px solid rgba(200, 200, 200, 0.15);

                            td {
                                padding: 10px;
                                color: rgba(60, 60, 60, 1);
                                word-break: break-word;
                                max-width: 300px;
                            }

                            &.alt-row {
                                background: rgba(250, 250, 250, 1);
                            }

                            &:hover {
                                background: rgba(240, 245, 255, 1);
                            }
                        }
                    }
                }

                .chart-container {
                    width: 100%;
                    height: 400px;
                    position: relative;
                }

                .null-chart-container {
                    width: 100%;
                    height: 300px;
                    position: relative;
                    margin-bottom: 20px;
                }

                .stats-grid {
                    display: grid;
                    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
                    gap: 15px;
                    margin-bottom: 25px;

                    .stat-card {
                        background: white;
                        border: 1px solid rgba(200, 200, 200, 0.3);
                        border-radius: 6px;
                        padding: 15px;
                        text-align: center;

                        .stat-label {
                            font-size: 12px;
                            color: rgba(120, 120, 120, 1);
                            margin: 0 0 8px 0;
                            font-weight: 500;
                        }

                        .stat-value {
                            font-size: 24px;
                            font-weight: 600;
                            color: rgba(69, 98, 213, 1);
                            margin: 0;
                        }
                    }
                }

                .columns-stats {
                    margin-top: 20px;

                    .columns-title {
                        font-size: 16px;
                        font-weight: 600;
                        color: rgba(0, 0, 0, 1);
                        margin: 0 0 15px 0;
                    }

                    .columns-list {
                        display: grid;
                        grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
                        gap: 12px;

                        .column-stat {
                            background: white;
                            border: 1px solid rgba(200, 200, 200, 0.3);
                            border-radius: 6px;
                            padding: 12px;

                            .col-name {
                                font-size: 14px;
                                font-weight: 600;
                                color: rgba(69, 98, 213, 1);
                                margin: 0 0 4px 0;
                            }

                            .col-type {
                                font-size: 12px;
                                color: rgba(120, 120, 120, 1);
                                margin: 0 0 8px 0;
                            }

                            .col-stats {
                                display: flex;
                                flex-wrap: wrap;
                                gap: 6px;

                                .stat-badge {
                                    font-size: 11px;
                                    background: rgba(240, 240, 240, 1);
                                    color: rgba(80, 80, 80, 1);
                                    padding: 3px 8px;
                                    border-radius: 3px;
                                    white-space: nowrap;
                                }
                            }
                        }
                    }
                }

                .null-details {
                    margin-top: 15px;

                    .null-detail-row {
                        display: flex;
                        align-items: center;
                        gap: 12px;
                        padding: 8px 0;
                        font-size: 13px;

                        .col-name {
                            flex: 0 0 150px;
                            color: rgba(0, 0, 0, 1);
                            font-weight: 500;
                        }

                        .null-count {
                            flex: 0 0 60px;
                            text-align: right;
                            color: rgba(100, 100, 100, 1);
                        }

                        .null-bar {
                            flex: 1 1 auto;
                            height: 20px;
                            background: rgba(240, 240, 240, 1);
                            border-radius: 3px;
                            overflow: hidden;
                            min-width: 100px;

                            .null-fill {
                                height: 100%;
                                background: rgba(191, 95, 95, 0.7);
                                transition: width 0.3s ease;
                            }
                        }

                        .null-percent {
                            flex: 0 0 50px;
                            text-align: right;
                            color: rgba(100, 100, 100, 1);
                        }
                    }
                }
            }
        }
    }
}

/* ── Explorer refresh ───────────────────────────────────────────── */
.title-block {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 24px;
    padding: 24px 30px !important;
    background: linear-gradient(180deg, rgba(248, 250, 255, 0.95), rgba(255, 255, 255, 0.98));
}

.title-copy { min-width: 0; }

.eyebrow {
    display: inline-block;
    margin-bottom: 6px;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.16em;
    color: rgba(69, 98, 213, 0.8);
}

.title-block .main-title {
    margin: 0 0 5px !important;
    font-size: 26px !important;
    line-height: 1.2;
}

.title-block .sub-title {
    margin: 0 !important;
    color: rgba(110, 116, 128, 1) !important;
}

.header-actions {
    display: flex;
    gap: 8px;
    flex-shrink: 0;
    padding-top: 6px;
}

.primary-btn,
.ghost-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    min-height: 36px;
    padding: 0 14px;
    border-radius: 7px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.16s ease, border-color 0.16s ease, transform 0.16s ease;
}

.primary-btn {
    border: 1px solid rgba(55, 82, 190, 0.9);
    background: linear-gradient(180deg, rgba(82, 111, 226, 1), rgba(62, 90, 202, 1));
    color: white;
    box-shadow: 0 4px 10px rgba(62, 90, 202, 0.18);
}

.primary-btn:hover:not(:disabled) { transform: translateY(-1px); }
.primary-btn:disabled { opacity: 0.55; cursor: not-allowed; }

.ghost-btn {
    border: 1px solid rgba(200, 205, 218, 0.9);
    background: rgba(255, 255, 255, 0.9);
    color: rgba(55, 62, 76, 1);
}

.ghost-btn:hover { background: rgba(244, 246, 252, 1); }

.alert-card {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 16px;
    padding: 11px 14px;
    border: 1px solid rgba(214, 120, 120, 0.35);
    border-radius: 8px;
    background: rgba(255, 245, 245, 1);
    color: rgba(150, 58, 58, 1);
    font-size: 13px;
}

.alert-card span { flex: 1; }
.alert-card button {
    border: 0;
    background: transparent;
    color: rgba(150, 58, 58, 1);
    font-weight: 600;
    cursor: pointer;
}

.control-card {
    margin-bottom: 18px;
    padding: 16px 18px 12px;
    border: 1px solid rgba(214, 219, 230, 0.9);
    border-radius: 10px;
    background: rgba(255, 255, 255, 0.92);
    box-shadow: 0 2px 6px rgba(25, 34, 56, 0.03);
}

.control-grid {
    display: grid;
    grid-template-columns: minmax(260px, 2fr) minmax(130px, 0.7fr) minmax(130px, 0.7fr);
    gap: 12px;
    align-items: end;
}

.control-field { display: flex; flex-direction: column; gap: 7px; min-width: 0; }
.control-field label { font-size: 12px; font-weight: 600; color: rgba(90, 98, 112, 1); }
.control-field-action { flex-direction: row; align-items: flex-end; }
.load-btn { width: 100%; min-height: 38px; }

.control-footer {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-top: 12px;
    padding-top: 10px;
    border-top: 1px solid rgba(228, 232, 240, 0.9);
    font-size: 12px;
    color: rgba(104, 112, 126, 1);
}

.control-footer .hint { margin-left: auto; color: rgba(145, 151, 164, 1); }

.status-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: rgba(180, 186, 198, 1);
}
.status-dot.active { background: rgba(52, 168, 113, 1); box-shadow: 0 0 0 3px rgba(52, 168, 113, 0.12); }

.overview-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 12px;
    margin-bottom: 16px;
}

.overview-card {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 14px 16px;
    border: 1px solid rgba(216, 221, 232, 0.9);
    border-radius: 10px;
    background: rgba(255, 255, 255, 0.94);
    box-shadow: 0 2px 6px rgba(25, 34, 56, 0.03);
}

.overview-icon {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 34px;
    height: 34px;
    flex: 0 0 34px;
    border-radius: 9px;
    background: rgba(235, 240, 255, 1);
    color: rgba(69, 98, 213, 1);
    font-size: 16px;
}

.overview-copy { min-width: 0; }
.overview-label { margin: 0; font-size: 11px; color: rgba(110, 118, 132, 1); }
.overview-value { margin: 2px 0 1px; font-size: 20px; line-height: 1.15; font-weight: 700; color: rgba(32, 38, 52, 1); }
.overview-hint { margin: 0; font-size: 11px; color: rgba(145, 151, 164, 1); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.explorer-card {
    border: 1px solid rgba(212, 218, 230, 0.95);
    border-radius: 12px;
    background: rgba(255, 255, 255, 0.95);
    box-shadow: 0 4px 14px rgba(25, 34, 56, 0.04);
    overflow: hidden;
}

.explorer-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    padding: 12px 16px;
    border-bottom: 1px solid rgba(225, 230, 240, 0.9);
    background: rgba(249, 251, 255, 0.8);
}

.view-tabs { display: flex; flex-wrap: wrap; gap: 4px; }

.view-tab {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 7px 11px;
    border: 1px solid transparent;
    border-radius: 7px;
    background: transparent;
    color: rgba(96, 104, 120, 1);
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
}

.view-tab:hover { background: rgba(238, 242, 252, 0.9); }
.view-tab.active {
    border-color: rgba(198, 210, 246, 1);
    background: rgba(255, 255, 255, 1);
    color: rgba(55, 82, 190, 1);
    box-shadow: 0 1px 4px rgba(55, 82, 190, 0.1);
}

.explorer-meta { flex-shrink: 0; font-size: 12px; color: rgba(128, 136, 150, 1); }

.table-panel, .analysis-panel { padding: 14px 16px 16px; }

.table-toolbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 10px;
}

.search-box {
    display: flex;
    align-items: center;
    gap: 7px;
    width: min(420px, 100%);
    height: 34px;
    padding: 0 10px;
    border: 1px solid rgba(210, 216, 229, 1);
    border-radius: 7px;
    background: rgba(255, 255, 255, 1);
    color: rgba(140, 147, 160, 1);
}

.search-box:focus-within { border-color: rgba(120, 145, 225, 0.8); box-shadow: 0 0 0 3px rgba(69, 98, 213, 0.08); }
.search-box input { flex: 1; min-width: 0; border: 0; outline: 0; background: transparent; font-size: 12px; color: rgba(40, 46, 60, 1); }
.search-clear { border: 0; background: transparent; color: rgba(120, 128, 142, 1); font-size: 17px; line-height: 1; cursor: pointer; }
.table-count { flex-shrink: 0; font-size: 12px; color: rgba(128, 136, 150, 1); }
.table-toolbar-right { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; justify-content: flex-end; }
.field-toggle { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: rgba(100, 108, 122, 1); cursor: pointer; white-space: nowrap; }
.field-toggle input { width: 13px; height: 13px; accent-color: rgba(69, 98, 213, 1); cursor: pointer; }
.hidden-fields { padding: 2px 7px; border-radius: 999px; background: rgba(241, 244, 251, 1); color: rgba(110, 118, 132, 1); font-size: 11px; white-space: nowrap; }

.table-panel .table-container {
    max-height: 58vh;
    overflow: auto;
    border: 1px solid rgba(219, 225, 237, 0.95);
    border-radius: 8px;
}

.table-panel .data-table { border: 0; min-width: 720px; }
.table-panel .data-table thead th {
    position: sticky;
    top: 0;
    z-index: 2;
    background: rgba(246, 248, 253, 0.98);
    border-bottom: 1px solid rgba(211, 219, 234, 1);
    padding: 9px 10px;
    vertical-align: middle;
}
.sortable-header { cursor: pointer; user-select: none; }
.sortable-header:hover { background: rgba(237, 242, 253, 1) !important; }
.th-inner { display: flex; align-items: center; gap: 6px; }
.th-name { max-width: 190px; overflow: hidden; text-overflow: ellipsis; }
.sort-icon { margin-left: auto; font-size: 10px; color: rgba(150, 158, 172, 1); }
.type-pill {
    display: inline-flex;
    align-items: center;
    height: 18px;
    padding: 0 6px;
    border-radius: 999px;
    background: rgba(235, 239, 248, 1);
    color: rgba(100, 110, 128, 1);
    font-size: 10px;
    font-weight: 600;
    white-space: nowrap;
}
.row-index {
    width: 42px;
    min-width: 42px;
    color: rgba(150, 157, 170, 1) !important;
    text-align: right !important;
    font-variant-numeric: tabular-nums;
    background: rgba(250, 251, 254, 0.9);
}
.table-panel .data-table tbody td { vertical-align: top; padding: 8px 10px; max-width: 360px; }
.cell-text { display: inline; white-space: pre-wrap; word-break: break-word; }
.cell-expand {
    margin-left: 6px;
    padding: 1px 5px;
    border: 1px solid rgba(198, 210, 246, 1);
    border-radius: 4px;
    background: rgba(246, 249, 255, 1);
    color: rgba(55, 82, 190, 1);
    font-size: 10px;
    cursor: pointer;
    white-space: nowrap;
}
.no-match { padding: 30px !important; text-align: center !important; color: rgba(140, 147, 160, 1) !important; }

.cell-detail {
    margin-top: 10px;
    padding: 10px 12px;
    border: 1px solid rgba(204, 215, 242, 1);
    border-radius: 8px;
    background: rgba(249, 251, 255, 1);
}
.cell-detail-head { display: flex; justify-content: space-between; gap: 12px; margin-bottom: 6px; font-size: 12px; font-weight: 700; color: rgba(55, 82, 190, 1); }
.cell-detail-head button { border: 0; background: transparent; color: rgba(110, 118, 132, 1); cursor: pointer; }
.cell-detail pre { max-height: 220px; margin: 0; overflow: auto; white-space: pre-wrap; word-break: break-word; font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 12px; line-height: 1.6; color: rgba(45, 52, 66, 1); }

.panel-toolbar { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 12px; }
.panel-toolbar h3 { margin: 0 0 3px; font-size: 16px; color: rgba(32, 38, 52, 1); }
.panel-toolbar p { margin: 0; font-size: 12px; color: rgba(130, 137, 150, 1); }
.inline-control { display: flex; align-items: center; gap: 8px; }
.inline-control label { font-size: 12px; color: rgba(100, 108, 122, 1); }
.panel-kpis { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; margin-bottom: 12px; }
.panel-kpis > div { padding: 9px 11px; border: 1px solid rgba(224, 229, 239, 1); border-radius: 7px; background: rgba(250, 251, 254, 1); }
.panel-kpis span { display: block; font-size: 11px; color: rgba(130, 137, 150, 1); }
.panel-kpis strong { display: block; margin-top: 2px; font-size: 15px; color: rgba(40, 46, 60, 1); }
.panel-kpis strong.truncate { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; }

.columns-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 10px; }
.column-card { padding: 12px; border: 1px solid rgba(219, 225, 237, 1); border-radius: 8px; background: rgba(255, 255, 255, 1); }
.column-card-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.column-name { overflow: hidden; text-overflow: ellipsis; font-size: 13px; font-weight: 700; color: rgba(42, 49, 64, 1); }
.column-meta { display: flex; flex-wrap: wrap; gap: 8px; margin: 6px 0; font-size: 11px; color: rgba(120, 128, 142, 1); }
.column-facts { margin-top: 6px; font-size: 11px; color: rgba(90, 100, 118, 1); }
.missing-track { height: 6px; overflow: hidden; border-radius: 999px; background: rgba(237, 240, 247, 1); }
.missing-track span { display: block; height: 100%; border-radius: inherit; background: linear-gradient(90deg, rgba(220, 150, 120, 0.9), rgba(191, 95, 95, 0.9)); }

.missing-list { margin-top: 6px; }
.missing-row { display: flex; align-items: center; gap: 10px; padding: 7px 0; border-bottom: 1px solid rgba(236, 239, 246, 0.9); font-size: 12px; }
.missing-row:last-child { border-bottom: 0; }
.missing-col { flex: 0 0 150px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: rgba(50, 58, 72, 1); font-weight: 600; }
.missing-row .missing-track { flex: 1; }
.missing-count, .missing-percent { flex: 0 0 74px; text-align: right; color: rgba(120, 128, 142, 1); font-variant-numeric: tabular-nums; }

.empty-state h3 { margin: 0 0 6px; font-size: 17px; color: rgba(55, 62, 76, 1); }
.empty-state p { max-width: 440px; line-height: 1.6; }

.dark {
    .title-block { background: linear-gradient(180deg, rgba(40, 44, 54, 0.98), rgba(36, 36, 36, 0.98)); border-bottom-color: rgba(80, 84, 95, 0.8); }
    .eyebrow { color: rgba(135, 158, 244, 0.9); }
    .title-block .main-title { color: whitesmoke !important; }
    .title-block .sub-title { color: rgba(170, 175, 186, 1) !important; }
    .ghost-btn { border-color: rgba(80, 86, 100, 1); background: rgba(50, 54, 64, 1); color: rgba(220, 224, 232, 1); }
    .ghost-btn:hover { background: rgba(60, 65, 77, 1); }
    .alert-card { border-color: rgba(160, 90, 90, 0.5); background: rgba(70, 45, 45, 1); color: rgba(240, 180, 180, 1); }
    .alert-card button { color: rgba(240, 180, 180, 1); }
    .control-card, .overview-card, .explorer-card { border-color: rgba(74, 80, 94, 1); background: rgba(44, 47, 55, 0.96); box-shadow: none; }
    .control-field label, .control-footer { color: rgba(170, 176, 188, 1); }
    .control-footer { border-top-color: rgba(74, 80, 94, 1); }
    .overview-icon { background: rgba(60, 70, 100, 1); color: rgba(150, 175, 245, 1); }
    .overview-value { color: rgba(236, 239, 245, 1); }
    .overview-label, .overview-hint, .explorer-meta, .table-count { color: rgba(150, 157, 170, 1); }
    .explorer-head { border-bottom-color: rgba(74, 80, 94, 1); background: rgba(39, 42, 50, 0.9); }
    .view-tab { color: rgba(175, 181, 193, 1); }
    .view-tab:hover { background: rgba(58, 63, 76, 0.9); }
    .view-tab.active { border-color: rgba(80, 100, 160, 1); background: rgba(52, 58, 74, 1); color: rgba(160, 180, 245, 1); }
    .search-box { border-color: rgba(74, 80, 94, 1); background: rgba(38, 41, 49, 1); color: rgba(140, 148, 162, 1); }
    .search-box input { color: rgba(230, 233, 240, 1); }
    .search-clear, .cell-detail-head button { color: rgba(170, 176, 188, 1); }
    .table-panel .table-container { border-color: rgba(74, 80, 94, 1); }
    .table-panel .data-table thead th { background: rgba(50, 54, 64, 0.98); border-bottom-color: rgba(78, 84, 98, 1); }
    .sortable-header:hover { background: rgba(60, 65, 78, 1) !important; }
    .type-pill { background: rgba(60, 66, 80, 1); color: rgba(190, 197, 210, 1); }
    .row-index { background: rgba(40, 43, 51, 0.95); color: rgba(145, 152, 165, 1) !important; }
    .cell-expand { border-color: rgba(78, 100, 160, 1); background: rgba(52, 60, 82, 1); color: rgba(160, 180, 245, 1); }
    .cell-detail { border-color: rgba(78, 92, 130, 1); background: rgba(40, 44, 54, 1); }
    .cell-detail-head { color: rgba(160, 180, 245, 1); }
    .cell-detail pre { color: rgba(220, 224, 232, 1); }
    .panel-toolbar h3 { color: rgba(236, 239, 245, 1); }
    .panel-toolbar p, .inline-control label { color: rgba(150, 157, 170, 1); }
    .panel-kpis > div, .column-card { border-color: rgba(74, 80, 94, 1); background: rgba(48, 52, 62, 1); }
    .panel-kpis span, .column-meta, .missing-count, .missing-percent { color: rgba(150, 157, 170, 1); }
    .panel-kpis strong, .column-name { color: rgba(230, 233, 240, 1); }
    .column-facts { color: rgba(170, 178, 192, 1); }
    .missing-track { background: rgba(62, 67, 80, 1); }
    .missing-row { border-bottom-color: rgba(67, 72, 85, 1); }
    .missing-col { color: rgba(220, 224, 232, 1); }
    .empty-state h3 { color: rgba(225, 229, 238, 1); }
}

.dark .field-toggle { color: rgba(175, 181, 193, 1); }
.dark .hidden-fields { background: rgba(60, 66, 80, 1); color: rgba(170, 176, 188, 1); }
.dark .table-toolbar-right { color: rgba(160, 167, 180, 1); }

@media (max-width: 1000px) {
    .overview-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .control-grid { grid-template-columns: 1fr 1fr; }
    .control-field-wide { grid-column: 1 / -1; }
}

@media (max-width: 640px) {
    .title-block { flex-direction: column; gap: 12px; padding: 18px 16px !important; }
    .header-actions { padding-top: 0; }
    .content-block { padding: 14px 16px !important; }
    .overview-grid { grid-template-columns: 1fr; }
    .control-grid { grid-template-columns: 1fr; }
    .control-field-wide { grid-column: auto; }
    .control-footer { flex-wrap: wrap; }
    .control-footer .hint { width: 100%; margin-left: 0; }
    .explorer-head { align-items: flex-start; flex-direction: column; gap: 8px; }
    .table-toolbar { align-items: flex-start; flex-direction: column; }
    .search-box { width: 100%; }
    .panel-toolbar { flex-direction: column; gap: 8px; }
    .panel-kpis { grid-template-columns: 1fr 1fr; }
    .missing-col { flex-basis: 100px; }
}

@keyframes spin {
    from { transform: rotate(0deg); }
    to { transform: rotate(360deg); }
}
</style>
