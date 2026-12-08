import tool from '../tools'
import { workspacePages } from '@/components/manage/team/permissions'

const AsyncLoad = tool.AsyncLoad
const workspaceComponent = () => AsyncLoad(() => import('@/components/manage/team/TeamWorkspace.vue'))

export default {
    path: '/m',
    component: () => AsyncLoad(() => import('@/views/manage/index.vue')),
    children: [
        ...Object.entries(workspacePages).map(([name, page]) => ({
            path: page.path.slice('/m/'.length),
            name,
            component: workspaceComponent,
            meta: { title: page.title, workspacePage: name }
        })),
        {
            path: 'reviews/:batchId',
            name: 'review-batch',
            component: workspaceComponent,
            meta: { title: '评测工作台', workspacePage: 'reviews' }
        },
        {
            path: 'source-lineage',
            redirect: to => ({
                path: '/m/materials',
                query: typeof to.query.source === 'string' ? { lineage: to.query.source } : {}
            })
        },
        { path: 'training', component: () => AsyncLoad(() => import('@/views/manage/training/index.vue')), meta: { title: '模型训练' } },
        { path: 'multimodal', component: () => AsyncLoad(() => import('@/views/manage/multimodal/index.vue')), meta: { title: '图片 VQA' } },
        { path: 'generation', component: () => AsyncLoad(() => import('@/views/manage/generation/index.vue')), meta: { title: '文本生成' } },
        {
            path: 'materials',
            component: () => AsyncLoad(() => import('@/views/manage/library/index.vue')),
            props: { mode: 'materials' },
            meta: { title: '原始数据集' }
        },
        {
            path: 'training-datasets',
            component: () => AsyncLoad(() => import('@/views/manage/library/index.vue')),
            props: { mode: 'drafts' },
            meta: { title: '生成数据集' }
        },
        {
            path: '',
            component: () => AsyncLoad(() => import('@/views/manage/dataflow/index.vue'))
        },
        {
            path: 'serving',
            component: () => AsyncLoad(() => import('@/views/manage/serving/index.vue')),
            meta: {
                title: 'Dataflow-Serving'
            }
        },
        {
            path: 'dm',
            component: () => AsyncLoad(() => import('@/views/manage/dbManager/index.vue')),
            meta: {
                title: 'Dataflow-DBManager'
            }
        },
        {
            path: 'prompts',
            component: () => AsyncLoad(() => import('@/views/manage/prompts/index.vue')),
            meta: {
                title: 'Dataflow-Prompts'
            }
        },
        {
            path: 'schemas',
            component: () => AsyncLoad(() => import('@/views/manage/schemas/index.vue')),
            meta: {
                title: 'Dataflow-Schemas'
            }
        },
        {
            path: 'dataviz',
            component: () => AsyncLoad(() => import('@/views/manage/dataViz/index.vue')),
            meta: {
                title: 'Dataflow-DataViz'
            }
        },
        {
            path: 'settings',
            component: () => AsyncLoad(() => import('@/views/manage/settings/index.vue')),
            meta: {
                title: 'Dataflow-Settings'
            }
        },
        {
            path: 'team-management',
            component: () => AsyncLoad(() => import('@/components/manage/team/TeamManagement.vue')),
            meta: { title: '成员与权限' }
        },
        {
            path: 'analysis',
            component: () => AsyncLoad(() => import('@/views/manage/analysis/index.vue')),
            meta: {
                title: 'Dataflow-Analysis'
            }
        }
    ],
    meta: {
        title: 'Dataflow-WebUI'
    }
}
