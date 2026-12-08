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
