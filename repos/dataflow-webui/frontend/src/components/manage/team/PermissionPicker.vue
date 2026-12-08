<template>
    <fieldset class="permissions">
        <legend>项目权限</legend>
        <div class="presets">
            <button v-for="(grants, name) in catalog.templates" :key="name" type="button"
                @click="$emit('update:modelValue', [...grants])">{{ name }}</button>
            <button type="button" @click="$emit('update:modelValue', [])">清空</button>
        </div>
        <small>模板会填入一组勾选项，可以继续调整。勾选操作权限时同时获得该模块的查看权限。</small>
        <div class="groups">
            <div v-for="(permissions, group) in catalog.groups" :key="group" class="permission-group">
                <div class="group-heading">
                    <strong>{{ group }}</strong>
                    <label>
                        <input type="checkbox" :checked="groupIsSelected(permissions)"
                            :indeterminate="groupIsPartial(permissions)"
                            :aria-label="`全选${group}权限`"
                            @change="toggleGroup(permissions, $event.target.checked)" />
                        全选
                    </label>
                </div>
                <label v-for="(name, permission) in permissions" :key="permission">
                    <input type="checkbox" :checked="modelValue.includes(permission)"
                        @change="toggle(permission, $event.target.checked)" />
                    {{ name }}
                </label>
            </div>
        </div>
    </fieldset>
</template>

<script setup>
const props = defineProps({ modelValue: Array, catalog: Object })
const emit = defineEmits(['update:modelValue'])
function toggle(permission, checked) {
    emit('update:modelValue', checked
        ? [...props.modelValue, permission]
        : props.modelValue.filter(value => value !== permission))
}
function groupIsSelected(permissions) {
    return Object.keys(permissions).every(permission => props.modelValue.includes(permission))
}
function groupIsPartial(permissions) {
    return !groupIsSelected(permissions) && Object.keys(permissions).some(permission => props.modelValue.includes(permission))
}
function toggleGroup(permissions, checked) {
    const keys = Object.keys(permissions)
    emit('update:modelValue', checked
        ? [...new Set([...props.modelValue, ...keys])]
        : props.modelValue.filter(permission => !keys.includes(permission)))
}
</script>

<style scoped>
.permissions { min-width: 0; padding: 0; margin: 18px 0 0; border: 0; }
legend { font-weight: 600; padding: 0; margin-bottom: 10px; }
.presets { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
.presets button { border-radius: 999px; padding: 4px 12px; }
small { color: var(--team-muted); }
.groups { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; margin-top: 12px; }
.permission-group { padding: 10px 12px; border: 1px solid var(--team-border); border-radius: 8px; }
.group-heading { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 4px; margin-bottom: 6px; }
.group-heading label { font-size: 12px; color: var(--team-muted); }
label { display: flex; align-items: center; gap: 6px; margin: 3px 0; min-height: 25px; cursor: pointer; }
input { appearance: auto; width: 16px; height: 16px; flex-shrink: 0; accent-color: var(--team-accent); }
@media (max-width: 680px) { .groups { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 380px) { .groups { grid-template-columns: 1fr; } }
</style>
