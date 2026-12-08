<template>
    <div class="review-math">
        <template v-for="(part, index) in parts" :key="index">
            <span v-if="part.html" class="formula" v-html="part.html"></span>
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
</style>
