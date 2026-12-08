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
