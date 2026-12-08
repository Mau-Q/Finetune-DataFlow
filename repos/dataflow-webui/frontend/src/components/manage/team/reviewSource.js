const paperHeading = /^[ \t]*\[论文标题\][ \t]*\r?$/m
const evidenceHeading = /^[ \t]*\[论文证据\][ \t]*\r?$/m
const evidenceMarker = /^[ \t]*\[(E\d+)[ \t]*[|｜][ \t]*([^|｜\]\r\n]+)[|｜][ \t]*PDF[ \t]*第[ \t]*(\d+)[ \t]*页[ \t]*\][ \t]*\r?$/gm

export function paperReviewSource(input) {
    if (typeof input !== 'string') return null
    const heading = paperHeading.exec(input)
    const marker = evidenceHeading.exec(input)
    if (!heading || !marker || marker.index <= heading.index) return null

    const title = input.slice(heading.index + heading[0].length, marker.index).trim()
    const body = input.slice(marker.index + marker[0].length).trim()
    if (!title || !body) return null

    const matches = [...body.matchAll(evidenceMarker)]
    const evidence = matches.map((match, index) => ({
        id: match[1],
        kind: match[2].trim(),
        page: Number(match[3]),
        text: body.slice(match.index + match[0].length, matches[index + 1]?.index).trim()
    }))
    if (!evidence.length || matches[0].index !== 0 || evidence.some(entry => !entry.text)) {
        return { title, evidence: [{ text: body }] }
    }
    return { title, evidence }
}

const questionMarker = /^[ \t]*问题[：:][ \t]*/gm
const dpoFields = ['prompt', 'chosen', 'rejected']

export function dpoReviewContent(trainingType, row) {
    if (trainingType && trainingType !== 'dpo') return null
    if (!row || !dpoFields.every(key => typeof row[key] === 'string' && row[key].trim())) return null

    const prompt = row.prompt
    const answers = [['chosen', row.chosen], ['rejected', row.rejected]]
    const extras = Object.entries(row).filter(([key]) => !dpoFields.includes(key))
    const content = { prompt, fields: [...answers, ...extras] }

    const heading = paperHeading.exec(prompt)
    const evidence = evidenceHeading.exec(prompt)
    if (!heading || !evidence || evidence.index <= heading.index) return content
    const preface = prompt.slice(0, heading.index).trim()
    if (preface && !/^依据以下材料[：:]$/.test(preface)) return content

    const questions = [...prompt.matchAll(questionMarker)].filter(match => match.index > evidence.index)
    if (questions.length !== 1) return content
    const [marker] = questions
    const question = prompt.slice(marker.index + marker[0].length).trim()
    const paper = paperReviewSource(prompt.slice(heading.index, marker.index))
    if (!question || !paper || [...question.matchAll(evidenceMarker)].length) return content

    return { ...content, paper, question }
}

export function previewReviewFiles(context, paper) {
    return paper ? [] : (context ?? []).filter(file => !/\.(?:json|jsonl|ndjson)$/i.test(file.name))
}
