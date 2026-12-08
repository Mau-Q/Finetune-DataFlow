import test from 'node:test'
import assert from 'node:assert/strict'
import { paperReviewSource, previewReviewFiles } from './reviewSource.js'

test('extracts the sample title and its cited evidence pages', () => {
    const input = '[论文标题]\r\nForCenNet\r\n\r\n[论文证据]\r\n[E1｜ablation｜PDF第7页]\r\nResults.\r\n\r\n[E3 | tables | PDF 第 18 页]\r\n| A | B |'
    assert.deepEqual(paperReviewSource(input), {
        title: 'ForCenNet',
        evidence: [
            { id: 'E1', kind: 'ablation', page: 7, text: 'Results.' },
            { id: 'E3', kind: 'tables', page: 18, text: '| A | B |' }
        ]
    })
})

test('keeps excerpts with incomplete citations and ordinary inputs readable', () => {
    const evidence = '[E1 | methods | PDF第?页]\nExcerpt.'
    assert.deepEqual(paperReviewSource('[论文标题]\nPaper\n[论文证据]\n'+evidence), {
        title: 'Paper', evidence: [{ text: evidence }]
    })
    assert.equal(paperReviewSource('Ordinary input'), null)
})

test('only embeds non-catalog task files for non-paper samples', () => {
    const files = [{ name: 'catalog.jsonl' }, { name: 'input.json' }, { name: 'reference.pdf' }]
    assert.deepEqual(previewReviewFiles(files, null), [{ name: 'reference.pdf' }])
    assert.deepEqual(previewReviewFiles(files, { title: 'A paper' }), [])
})
