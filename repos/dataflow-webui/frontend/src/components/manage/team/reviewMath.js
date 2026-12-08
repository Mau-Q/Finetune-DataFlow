import katex from 'katex'
import MarkdownIt from 'markdown-it'

const tableMarkdown = new MarkdownIt('zero', { html: false }).enable('table')
const tableAttributes = String.raw`(?:\s+(?:[^<>"']|"[^"]*"|'[^']*')*)?`
const htmlTable = String.raw`(?<htmlTable><table${tableAttributes}>[\s\S]*?<\/table\s*>)`
const tableTag = new RegExp(String.raw`<(\/?)(table|thead|tbody|tfoot|tr|td|th)${tableAttributes}>`, 'gi')
const allowedTableChildren = {
    table: ['thead', 'tbody', 'tfoot', 'tr'],
    thead: ['tr'],
    tbody: ['tr'],
    tfoot: ['tr'],
    tr: ['td', 'th']
}
const patterns = [
    new RegExp(htmlTable),
    /(?<table>^[ \t]*\|[^\r\n]+\|[ \t]*\r?\n[ \t]*\|[ \t:|\-]+\|[ \t]*(?:\r?\n[ \t]*\|[^\r\n]+\|[ \t]*)*)/,
    /(?<!\\)\$\$(?<blockDollars>[\s\S]+?)(?<!\\)\$\$/,
    /(?<!\\)\\\[(?<blockBrackets>[\s\S]+?)\\\]/,
    /(?<!\\)(?<bareAligned>\\begin\{aligned\}[\s\S]*?\\end\{aligned\}(?:[ \t]*\\tag\*?\{[^{}\r\n]*\})?)/,
    /(?<taggedLine>^[ \t]*(?=[^\r\n$]*(?:=|[_^]|\\(?:frac|sum|int|prod)\b))[^\r\n$]+?\\tag\*?\{[^{}\r\n]*\}[ \t]*(?=\r?$))/,
    // PDF extraction can leave an entire equation on a line without delimiters.
    /(?<bareEquation>^[ \t]*(?=\\[A-Za-z]+|[^\r\n$]*\\(?:frac|sqrt|sum|prod|int|mathop|operatorname)\b)(?:\\(?:mathit|mathrm|mathbf|mathsf|mathcal|mathbb|operatorname\*?)[ \t]*\{[^{}\r\n]+\}|\\[A-Za-z]+|[A-Za-z])(?:[ \t]*[_^][ \t]*(?:\{[^{}\r\n]*\}|[A-Za-z0-9]))*[ \t]*=[^\r\n$]+)(?=\r?$)/,
    /(?<!\\)\\\((?<inlineParens>.+?)\\\)/,
    // Require single dollars to touch the formula. A closing dollar followed
    // by a digit is treated as currency (for example, "$20 to $30").
    /(?<![\\$])\$(?![\s$])(?<inlineDollars>(?:\\.|[^\\$\r\n])+?)(?<!\s)\$(?![\d$])/,
    /(?<![\\*])\*\*(?<bold>[^*\r\n]+)\*\*(?!\*)/,
    /<(?<scriptTag>sup|sub)>(?<scriptText>[^<>\r\n]+)<\/\k<scriptTag>>/
]
const markup = new RegExp(patterns.map(pattern => pattern.source).join('|'), 'gmi')

const tableCellMarkup = new RegExp(patterns.slice(2).map(pattern => pattern.source).join('|'), 'gmi')

tableMarkdown.renderer.rules.text = (tokens, index) => renderInline(tokens[index].content)

function renderInline(value) {
    const escape = tableMarkdown.utils.escapeHtml
    return splitMarkup(value, tableCellMarkup).map(part => {
        if (part.html) return part.html
        const text = escape(part.text)
        return part.scriptTag ? '<' + part.scriptTag + '>' + text + '</' + part.scriptTag + '>' : text
    }).join('')
}

function cellSpans(source) {
    const spans = new Map()
    const attributes = /([^\s=<>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s<>]+)))?/g
    for (const [, name, doubleQuoted, singleQuoted, unquoted] of source.matchAll(attributes)) {
        const key = name.toLowerCase()
        if (key !== 'rowspan' && key !== 'colspan') continue
        const value = doubleQuoted ?? singleQuoted ?? unquoted ?? ''
        if (/^[1-9]\d{0,2}$/.test(value)) spans.set(key, value)
    }
    return Array.from(spans, ([key, value]) => ' ' + key + '="' + value + '"').join('')
}

function renderHtmlTable(source) {
    // Rebuild the table with known elements and numeric spans. Cell contents
    // go through the same text and math renderer used by Markdown tables.
    const stack = []
    const output = []
    let start = 0
    let cellCount = 0
    for (const match of source.matchAll(tableTag)) {
        const [tag, closing, rawName] = match
        const name = rawName.toLowerCase()
        const parent = stack.at(-1)
        const text = source.slice(start, match.index)
        const inCell = parent === 'td' || parent === 'th'
        if (inCell) {
            const decoded = text.replace(/&(?:#[xX][\da-fA-F]+|#\d+|[A-Za-z][A-Za-z0-9]*);/g, tableMarkdown.utils.unescapeAll)
            output.push(renderInline(decoded))
        } else if (text.trim()) {
            return null
        }
        if (closing) {
            if (parent !== name) return null
            stack.pop()
            output.push('</' + name + '>')
        } else {
            if (parent ? !allowedTableChildren[parent]?.includes(name) : name !== 'table' || start !== 0) return null
            const cell = name === 'td' || name === 'th'
            cellCount += Number(cell)
            const spans = cell ? cellSpans(tag.slice(1 + rawName.length, -1)) : ''
            output.push('<' + name + spans + '>')
            stack.push(name)
        }
        start = match.index + tag.length
    }
    return stack.length || !cellCount || source.slice(start).trim() ? null : output.join('')
}

function renderPart(groups) {
    if (groups.htmlTable !== undefined) {
        const table = renderHtmlTable(groups.htmlTable)
        return table ? { table } : null
    }
    if (groups.table !== undefined) {
        const table = tableMarkdown.render(groups.table)
        return table.startsWith('<table>') ? { table } : null
    }
    if (groups.bold !== undefined) {
        return { html: '<strong>' + renderInline(groups.bold) + '</strong>' }
    }
    if (groups.scriptTag !== undefined) {
        return { scriptTag: groups.scriptTag.toLowerCase(), text: groups.scriptText }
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
