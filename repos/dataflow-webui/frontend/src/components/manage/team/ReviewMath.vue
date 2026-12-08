<template>
    <div class="review-math">
        <template v-for="(part, index) in parts" :key="index">
            <span v-if="part.html" class="formula" v-html="part.html"></span>
            <div v-else-if="part.table" class="review-table" v-html="part.table"></div>
            <component :is="part.scriptTag" v-else-if="part.scriptTag">{{ part.text }}</component>
            <template v-else>{{ part.text }}</template>
        </template>
    </div>
</template>

<script setup>
import { computed } from 'vue'
import 'katex/dist/katex.min.css'
import { reviewMathParts } from './reviewMath'

const props = defineProps({ text: { type: String, required: true } })
const parts = computed(() => reviewMathParts(props.text))
</script>

<style scoped>
.review-math {
    margin-top: 7px;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
.formula :deep(.katex-display) {
    max-width: 100%;
    overflow-x: auto;
    overflow-y: hidden;
}
.review-table {
    max-width: 100%;
    overflow-x: auto;
    white-space: normal;
}
.review-table :deep(table) {
    border-collapse: collapse;
}
.review-table :deep(th),
.review-table :deep(td) {
    border: 1px solid var(--team-border, #d5d9e1);
    padding: 6px 10px;
}
.review-math sup,
.review-math sub {
    font-size: 0.75em;
    line-height: 0;
}
.review-math sup {
    vertical-align: super;
}
.review-math sub {
    vertical-align: sub;
}
</style>
