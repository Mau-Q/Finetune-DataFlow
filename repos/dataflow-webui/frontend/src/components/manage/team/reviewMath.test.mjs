import test from 'node:test'
import assert from 'node:assert/strict'
import { reviewMathParts } from './reviewMath.js'

test('renders inline formulas in review evidence and supports display delimiters', () => {
    const source = String.raw`shape-GRAF, $\pi ^ { s h a p e }$。
$$\frac{1}{2}$$
\[\mathbf{S}\] and \(x_i\)`
    const parts = reviewMathParts(source)
    const formulas = parts.filter(part => part.html).map(part => part.html)
    assert.equal(parts[0].text, 'shape-GRAF, ')
    assert.equal(parts[2].text, '。\n')
    assert.equal(formulas.length, 4)
    assert.match(formulas[0], /π/)
    assert.match(formulas[1], /katex-display/)
    assert.match(formulas[2], /katex-display/)
    assert.doesNotMatch(formulas[3], /katex-display/)
})

test('preserves prose, prices, unsupported formulas and untrusted markup as text', () => {
    const source = String.raw`<b>literal</b> $20 to $30. $\unsupported{a}$, then $\pi$.`
    const parts = reviewMathParts(source)
    assert.equal(parts.length, 3)
    assert.equal(parts[0].text, source.slice(0, source.lastIndexOf(String.raw`$\pi$`)))
    assert.match(parts[1].html, /π/)
    assert.equal(parts[2].text, '.')
})

test('renders a bare aligned block and its adjacent equation number', () => {
    const aligned = String.raw`\begin{aligned}\frac{\boldsymbol{Q} \cdot \left( f_{K}(\boldsymbol{e}_{w}+\alpha_{k} \delta) \right)^{\top}}{\sqrt{d_{k}}}= & \frac{\boldsymbol{Q} \cdot \left( f_{K}(\boldsymbol{e}_{w}) \right)^{\top}}{\sqrt{d_{k}}} \\& + \alpha_{k} \frac{\boldsymbol{Q} \cdot \left( f_{K}(\delta) \right)^{\top}}{\sqrt{d_{k}}},\end{aligned}\tag{6}`
    const source = 'Evidence\n' + aligned + '\n\nNext paragraph with $x_i$.'
    const parts = reviewMathParts(source)
    assert.equal(parts[0].text, 'Evidence\n')
    assert.match(parts[1].html, /katex-display/)
    assert.match(parts[1].html, /class="katex-tag"/)
    assert.match(parts[1].html, /\(6\)/)
    assert.equal(parts[2].text, '\n\nNext paragraph with ')
    assert.doesNotMatch(parts[3].html, /katex-display/)
})

test('still handles delimited aligned and preserves incomplete blocks', () => {
    const source = String.raw`$$\begin{aligned}a &= b\end{aligned}$$
\begin{aligned}c &= d`
    const parts = reviewMathParts(source)
    assert.equal(parts.length, 2)
    assert.match(parts[0].html, /katex-display/)
    assert.equal(parts[1].text, '\n' + String.raw`\begin{aligned}c &= d`)
})

test('renders the two extracted equations ending with tag 8', () => {
    const source = String.raw`L _ { \mathrm { E D } } = - \sum _ { i = 1 } ^ { n } \sum _ { j \in \mathrm { B I O } } y _ { i , j } \log \hat { y } _ { i , j }\tag{8}
f _ { q } = ( 1 - \delta ) . f _ { q } + \delta . \hat { f } _ { t } ( \mathcal { G } )\tag{8}
See equation \tag{8}.`
    const parts = reviewMathParts(source)
    assert.equal(parts.filter(part => part.html).length, 2)
    assert.match(parts[0].html, /<mtext>\(8\)<\/mtext>/)
    assert.match(parts[2].html, /<mtext>\(8\)<\/mtext>/)
    assert.equal(parts[3].text, '\nSee equation \\tag{8}.')
})

test('supports plain superscripts and subscripts without interpreting other HTML', () => {
    assert.deepEqual(reviewMathParts('<sup>†</sup>(partially) self-evaluated and H<sub>2</sub>O <sup class="note">x</sup>'), [
        { scriptTag: 'sup', text: '†' },
        { text: '(partially) self-evaluated and H' },
        { scriptTag: 'sub', text: '2' },
        { text: 'O <sup class="note">x</sup>' }
    ])
})

test('renders the evidence table and leaves an adjacent caption as prose', () => {
    const source = 'Evidence\n| | Vanilla | MSLM |\n| --- | --- | --- |\n| PubMedBERT | 89.8 | 93.8±0.4 |\n| <b>other</b> | 1 | 2 |\nTable 13: Exact match'
    const parts = reviewMathParts(source)
    assert.equal(parts.length, 3)
    assert.match(parts[1].table, /^<table>/)
    assert.match(parts[1].table, /<td>93\.8±0\.4<\/td>/)
    assert.match(parts[1].table, /&lt;b&gt;other&lt;\/b&gt;/)
    assert.equal(parts[2].text, '\nTable 13: Exact match')
})

test('renders scripts and LaTeX in table cells while escaping other tags', () => {
    const parts = reviewMathParts('| Interval | Score |\n| --- | --- |\n| [t<sub>stop</sub>,t<sub>early</sub>] | $x_i^2$<sup>†</sup> <b>literal</b> |')
    assert.equal(parts.length, 1)
    assert.match(parts[0].table, /\[t<sub>stop<\/sub>,t<sub>early<\/sub>\]/)
    assert.match(parts[0].table, /class="katex"/)
    assert.match(parts[0].table, /<sup>†<\/sup>/)
    assert.match(parts[0].table, /&lt;b&gt;literal&lt;\/b&gt;/)
})

test('renders the untagged standalone selection equation from paper evidence', () => {
    const equation = String.raw`\psi _ { k } = \mathop { \operatorname { a r g } \operatorname* { m a x } } _ { \psi \subseteq \mathcal { B } } \sum _ { b \in \psi } \pi _ { b } \quad \operatorname { s . t . } \quad | \psi | = m _ { k } ,`
    const parts = reviewMathParts('Excerpt\n' + equation + '\nThe next paragraph.')
    assert.equal(parts[0].text, 'Excerpt\n')
    assert.match(parts[1].html, /katex-display/)
    assert.match(parts[1].html, /∑/)
    assert.equal(parts[2].text, '\nThe next paragraph.')
})

test('keeps prose and incomplete bare formulas as text', () => {
    const prose = String.raw`A = a plain assignment.
B = a prose mention of \psi
\psi _ { k } = \unsupported{a}`
    assert.deepEqual(reviewMathParts(prose), [{ text: prose }])
})

test('renders strong emphasis and inline math while preserving literal markup safely', () => {
    const parts = reviewMathParts('See **1)** and **2)**, then **$x_i$ <b>literal</b>**.')
    assert.equal(parts[1].html, '<strong>1)</strong>')
    assert.equal(parts[3].html, '<strong>2)</strong>')
    assert.match(parts[5].html, /^<strong>.*class="katex"/)
    assert.match(parts[5].html, /&lt;b&gt;literal&lt;\/b&gt;/)
})

test('renders the NTED equation with a formatted name on the left and no delimiters', () => {
    const equation = String.raw`\mathit { N T E D } = 1 - \frac { 1 } { N } \sum _ { i = 1 } ^ { N } \operatorname { T D } \left( t _ { i } , \hat { t } _ { i } \right) / \operatorname* { m a x } \left( \operatorname { n o d e } ( t _ { i } ) , \operatorname { n o d e } ( \hat { t } _ { i } ) \right)`
    const parts = reviewMathParts(equation)
    assert.equal(parts.length, 1)
    assert.match(parts[0].html, /katex-display/)
    assert.match(parts[0].html, /∑/)
})

test('renders HTML evidence table spans, formulas, and captions', () => {
    const source = [
        '<TABLE><thead><tr><th rowspan="2">Model</th><th colspan="2">Text-only</th></tr>',
        '<tr><th>Acc</th><th>Rate</th></tr></thead>',
        '<tbody><tr><td>Adaptive GRPO</td><td>$x_i^2$</td><td>0.25<sup>†</sup></td></tr></tbody></TABLE>',
        'Table 8: The ablation study of Adaptive GRPO.'
    ].join('\n')
    const parts = reviewMathParts(source)
    assert.equal(parts.length, 2)
    assert.match(parts[0].table, /<th rowspan="2">Model<\/th>/)
    assert.match(parts[0].table, /<th colspan="2">Text-only<\/th>/)
    assert.match(parts[0].table, /class="katex"/)
    assert.match(parts[0].table, /<td>0\.25<sup>†<\/sup><\/td>/)
    assert.equal(parts[1].text, '\nTable 8: The ablation study of Adaptive GRPO.')
})

test('keeps non-table markup and invalid spans inert in HTML evidence', () => {
    const source = '<table id="ignore"><tr><td rowspan=-2 title="colspan=3" colspan="2" style="color:red"><img src=x onerror=alert(1)>A &amp; B &#60;b&#62;</td></tr></table>'
    const [part] = reviewMathParts(source)
    assert.equal(part.table, '<table><tr><td colspan="2">&lt;img src=x onerror=alert(1)&gt;A &amp; B &lt;b&gt;</td></tr></table>')
    const incomplete = '<table><tr><td>Incomplete</tr></table>'
    assert.deepEqual(reviewMathParts(incomplete), [{ text: incomplete }])
})
