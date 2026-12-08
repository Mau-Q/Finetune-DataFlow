import katex from 'katex'
import MarkdownIt from 'markdown-it'

const tableMarkdown = new MarkdownIt('zero', { html: false }).enable('table')
const patterns = [
    /(?<table>^[ \t]*\|[^\r\n]+\|[ \t]*\r?\n[ \t]*\|[ \t:|\-]+\|[ \t]*(?:\r?\n[ \t]*\|[^\r\n]+\|[ \t]*)*)/,
    /(?<!\\)\$\$(?<blockDollars>[\s\S]+?)(?<!\\)\$\$/,
    /(?<!\\)\\\[(?<blockBrackets>[\s\S]+?)\\\]/,
    /(?<!\\)(?<bareAligned>\\begin\{aligned\}[\s\S]*?\\end\{aligned\}(?:[ \t]*\\tag\*?\{[^{}\r\n]*\})?)/,
    /(?<taggedLine>^[ \t]*(?=[^\r\n$]*(?:=|[_^]|\\(?:frac|sum|int|prod)\b))[^\r\n$]+?\\tag\*?\{[^{}\r\n]*\}[ \t]*(?=\r?$))/,
    // PDF extraction can leave an entire equation on a line without delimiters.
    /(?<bareEquation>^[ \t]*(?=\\[A-Za-z]+|[^\r\n$]*\\(?:frac|sqrt|sum|prod|int|mathop|operatorname)\b)(?:\\[A-Za-z]+|[A-Za-z])(?:[ \t]*[_^][ \t]*(?:\{[^{}\r\n]*\}|[A-Za-z0-9]))*[ \t]*=[^\r\n$]+)(?=\r?$)/,
    /(?<!\\)\\\((?<inlineParens>.+?)\\\)/,
    // Require single dollars to touch the formula. A closing dollar followed
    // by a digit is treated as currency (for example, "$20 to $30").
    /(?<![\\$])\$(?![\s$])(?<inlineDollars>(?:\\.|[^\\$\r\n])+?)(?<!\s)\$(?![\d$])/,
    /(?<![\\*])\*\*(?<bold>[^*\r\n]+)\*\*(?!\*)/,
    /<(?<scriptTag>sup|sub)>(?<scriptText>[^<>\r\n]+)<\/\k<scriptTag>>/
]
const markup = new RegExp(patterns.map(pattern => pattern.source).join('|'), 'gm')

const tableCellMarkup = new RegExp(patterns.slice(1).map(pattern => pattern.source).join('|'), 'gm')

tableMarkdown.renderer.rules.text = (tokens, index) => renderInline(tokens[index].content)

function renderInline(value) {
    const escape = tableMarkdown.utils.escapeHtml
    return splitMarkup(value, tableCellMarkup).map(part => {
        if (part.html) return part.html
        const text = escape(part.text)
        return part.scriptTag ? '<' + part.scriptTag + '>' + text + '</' + part.scriptTag + '>' : text
    }).join('')
}

function renderPart(groups) {
    if (groups.table !== undefined) {
        const table = tableMarkdown.render(groups.table)
        return table.startsWith('<table>') ? { table } : null
    }
    if (groups.bold !== undefined) {
        return { html: '<strong>' + renderInline(groups.bold) + '</strong>' }
    }
    if (groups.scriptTag !== undefined) {
        return { scriptTag: groups.scriptTag, text: groups.scriptText }
    }
    const block = groups.blockDollars ?? groups.blockBrackets ?? groups.bareAligned ?? groups.taggedLine ?? groups.bareEquation
    const formula = block ?? groups.inlineParens ?? groups.inlineDollars
    try {
        return { html: katex.renderToString(formula, { displayMode: block !== undefined, trust: false, maxSize: 20 }) }
    } catch (error) {
        if (!(error instanceof katex.ParseError)) throw error
        return null
    }
}

function splitMarkup(text, pattern) {
    const parts = []
    let start = 0
    for (const match of text.matchAll(pattern)) {
        const rendered = renderPart(match.groups)
        if (!rendered) continue
        if (match.index > start) parts.push({ text: text.slice(start, match.index) })
        parts.push(rendered)
        start = match.index + match[0].length
    }
    if (start < text.length) parts.push({ text: text.slice(start) })
    return parts
}

export function reviewMathParts(text) {
    return splitMarkup(text, markup)
}
