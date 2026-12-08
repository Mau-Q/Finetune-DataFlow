import katex from 'katex'
import MarkdownIt from 'markdown-it'

const tableMarkdown = new MarkdownIt('zero', { html: false }).enable('table')
const patterns = [
    /(?<table>^[ \t]*\|[^\r\n]+\|[ \t]*\r?\n[ \t]*\|[ \t:|\-]+\|[ \t]*(?:\r?\n[ \t]*\|[^\r\n]+\|[ \t]*)*)/,
    /(?<!\\)\$\$(?<blockDollars>[\s\S]+?)(?<!\\)\$\$/,
    /(?<!\\)\\\[(?<blockBrackets>[\s\S]+?)\\\]/,
    /(?<!\\)(?<bareAligned>\\begin\{aligned\}[\s\S]*?\\end\{aligned\}(?:[ \t]*\\tag\*?\{[^{}\r\n]*\})?)/,
    /(?<taggedLine>^[ \t]*(?=[^\r\n$]*(?:=|[_^]|\\(?:frac|sum|int|prod)\b))[^\r\n$]+?\\tag\*?\{[^{}\r\n]*\}[ \t]*(?=\r?$))/,
    /(?<!\\)\\\((?<inlineParens>.+?)\\\)/,
    // Require single dollars to touch the formula. A closing dollar followed
    // by a digit is treated as currency (for example, "$20 to $30").
    /(?<![\\$])\$(?![\s$])(?<inlineDollars>(?:\\.|[^\\$\r\n])+?)(?<!\s)\$(?![\d$])/,
    /<(?<scriptTag>sup|sub)>(?<scriptText>[^<>\r\n]+)<\/\k<scriptTag>>/
]
const markup = new RegExp(patterns.map(pattern => pattern.source).join('|'), 'gm')

function renderPart(groups) {
    if (groups.table !== undefined) {
        const table = tableMarkdown.render(groups.table)
        return table.startsWith('<table>') ? { table } : null
    }
    if (groups.scriptTag !== undefined) {
        return { scriptTag: groups.scriptTag, text: groups.scriptText }
    }
    const block = groups.blockDollars ?? groups.blockBrackets ?? groups.bareAligned ?? groups.taggedLine
    const formula = block ?? groups.inlineParens ?? groups.inlineDollars
    try {
        return { html: katex.renderToString(formula, { displayMode: block !== undefined, trust: false, maxSize: 20 }) }
    } catch (error) {
        if (!(error instanceof katex.ParseError)) throw error
        return null
    }
}

export function reviewMathParts(text) {
    const parts = []
    let start = 0
    for (const match of text.matchAll(markup)) {
        const rendered = renderPart(match.groups)
        if (!rendered) continue
        if (match.index > start) parts.push({ text: text.slice(start, match.index) })
        parts.push(rendered)
        start = match.index + match[0].length
    }
    if (start < text.length) parts.push({ text: text.slice(start) })
    return parts
}
