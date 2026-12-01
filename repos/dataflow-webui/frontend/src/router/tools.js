import { defineAsyncComponent, h } from 'vue'
import loading from "@/components/general/loading.vue";

const PageLoadError = {
    props: { error: Error },
    render() {
        const assetFailed = /dynamically imported module|importing a module script|imported module|preload CSS|loading chunk/i
            .test(this.error?.message || '')
        return h('section', { role: 'alert', style: 'padding:32px' }, [
            h('p', assetFailed
                ? '页面文件加载失败，可能是 WebUI 已更新。请重新加载当前页面。'
                : '页面加载失败，请检查本地服务后重试。'),
            h('button', { onClick: () => window.location.reload() }, '重新加载')
        ])
    }
}

const AsyncLoad = function (component) {
    const AsyncComp = defineAsyncComponent({
        loader: component,
        loadingComponent: loading,
        errorComponent: PageLoadError,
        delay: 200,
        timeout: 10000
    });
    return Promise.resolve({
        render() {
            return h(AsyncComp);
        }
    });
};

export default {
    AsyncLoad
};
