import test from 'node:test'
import assert from 'node:assert/strict'
import { dpoReviewContent, paperReviewSource, previewReviewFiles } from './reviewSource.js'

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

test('uses the DPO prompt for evidence and puts Chosen before Rejected', () => {
    const prompt = '依据以下材料：\n[论文标题]\nTrajectoryFormer\n\n[论文证据]\n[E3｜unknown｜PDF第6页]\nWaymo 3D MOT.\n问题：说明实验设置。\n请结合证据。'
    const row = { chosen: 'A', prompt, rejected: 'B', extra: 'metadata' }
    const result = dpoReviewContent('dpo', row)
    assert.equal(result.question, '说明实验设置。\n请结合证据。')
    assert.deepEqual(result.paper, {
        title: 'TrajectoryFormer',
        evidence: [{ id: 'E3', kind: 'unknown', page: 6, text: 'Waymo 3D MOT.' }]
    })
    assert.deepEqual(result.fields, [['chosen', 'A'], ['rejected', 'B'], ['extra', 'metadata']])
})

test('supports untyped legacy DPO and keeps the full prompt if it cannot split safely', () => {
    const simple = { prompt: 'Compare these models.', chosen: 'A', rejected: 'B' }
    assert.equal(dpoReviewContent(undefined, simple).prompt, simple.prompt)
    assert.equal(dpoReviewContent('sft', simple), null)
    assert.equal(dpoReviewContent('dpo', { ...simple, rejected: '' }), null)
    const prompt = 'Answer in Chinese.\n[论文标题]\nPaper\n[论文证据]\nExcerpt.\n问题：Question.'
    const result = dpoReviewContent('dpo', { ...simple, prompt })
    assert.equal(result.prompt, prompt)
    assert.equal(result.paper, undefined)
    const ambiguous = '[论文标题]\nPaper\n[论文证据]\nExcerpt.\n问题：First.\n问题：Second.'
    assert.equal(dpoReviewContent('dpo', { ...simple, prompt: ambiguous }).paper, undefined)
})
