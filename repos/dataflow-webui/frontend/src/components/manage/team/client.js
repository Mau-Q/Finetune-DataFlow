import axios from 'axios'
export const team = { enabled: false, development: false, viewer: '', csrf: '', project: '', version: 0 }
export function installTeamTransport(client) {
    client.interceptors.request.use((config) => {
        if (team.enabled && String(config.url).startsWith('/api/')) {
            config.headers['X-CSRF-Token'] = team.csrf
            config.headers['X-Project-ID'] = team.project
            config.headers['If-Match'] = String(team.version)
        }
        return config
    })
    client.interceptors.response.use((response) => {
        const value = response.headers['x-resource-version']
        if (value !== undefined) team.version = Math.max(team.version, Number(value))
        return response
    })
}
installTeamTransport(axios)
export async function request(path, body, method = body === undefined ? 'GET' : 'POST') {
    const response = await fetch(path, {
        method,
        credentials: 'same-origin',
        headers: {
            'Content-Type': 'application/json',
            'X-CSRF-Token': team.csrf,
            'X-Project-ID': team.project
        },
        body: body === undefined ? undefined : JSON.stringify(body)
    })
    const text = await response.text()
    let data
    try { data = JSON.parse(text) } catch {
        const error = new Error(response.ok ? '服务返回了无法识别的数据' : `服务请求失败（${response.status}）。操作可能仍在后台完成，请刷新列表确认后再重试。`)
        error.status = response.status
        throw error
    }
    if (!response.ok) {
        const error = new Error(data.detail || data.message || '操作失败')
        error.status = response.status
        throw error
    }
    return data.data ?? data
}
