import katex from 'katex'

// Check block delimiters first. Single dollars must touch the formula, and a
// closing dollar cannot be followed by a digit (for example, "$20 to $30").
const math = /(?<!\\)\$\$([\s\S]+?)(?<!\\)\$\$|(?<!\\)\\\[([\s\S]+?)\\\]|(?<!\\)\\\((.+?)\\\)|(?<![\\$])\$(?![\s$])((?:\\.|[^\\$\r\n])+?)(?<!\s)\$(?![\d$])/g

export function reviewMathParts(text) {
    const parts = []
    let start = 0
    for (const match of text.matchAll(math)) {
        const [, blockDollars, blockBrackets, inlineParens, inlineDollars] = match
        const displayMode = blockDollars !== undefined || blockBrackets !== undefined
        const formula = blockDollars ?? blockBrackets ?? inlineParens ?? inlineDollars
        try {
            const html = katex.renderToString(formula, { displayMode, trust: false, maxSize: 20 })
            if (match.index > start) parts.push({ text: text.slice(start, match.index) })
            parts.push({ html })
            start = match.index + match[0].length
        } catch (error) {
            if (!(error instanceof katex.ParseError)) throw error
        }
    }
    if (start < text.length) parts.push({ text: text.slice(start) })
    return parts
}
