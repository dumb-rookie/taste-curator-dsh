/**
 * 我选我爱 — 把技能以 embedded skill 的方式注册进 DSH 的技能目录。
 *
 * 不落地到 ~/.dsh/skills，也不用文件系统 provider：插件自己的 package 里带着
 * 技能文件，apply 时读 SKILL.md、剥掉 frontmatter，交给 ctx.skills.register()。
 * resourceBase 指向本包的 skill/ 目录，所以正文里的 references/、scripts/ 相对
 * 路径能解析成绝对路径。
 */
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'taste-curator-skill'
export const inject = ['skills']

const SKILL_DIR = join(dirname(fileURLToPath(import.meta.url)), 'skill')

/** 极简 frontmatter 解析：只取 `key: value` 行，我们的值都是单行。 */
function splitFrontmatter(text) {
  text = text.replace(/^\uFEFF/, '').replace(/\r\n/g, '\n')
  if (!text.startsWith('---\n')) return { meta: {}, body: text }
  const close = text.indexOf('\n---', 4)
  if (close < 0) return { meta: {}, body: text }
  const head = text.slice(4, close)
  const bodyStart = text.indexOf('\n', close + 1)
  const meta = {}
  for (const line of head.split('\n')) {
    const m = /^([A-Za-z0-9_-]+):\s*(.*)$/.exec(line)
    if (m !== null && m[1] !== '') meta[m[1]] = m[2].trim()
  }
  return { meta, body: bodyStart < 0 ? '' : text.slice(bodyStart + 1).replace(/^\n+/, '') }
}

export function apply(ctx) {
  const raw = readFileSync(join(SKILL_DIR, 'SKILL.md'), 'utf8')
  const { meta, body } = splitFrontmatter(raw)
  return ctx.skills.register({
    name: meta.name ?? 'taste-curator',
    description: meta.description ?? '突破平台算法的信息茧房，每天只看想看又值得看的内容。',
    content: body,
    source: 'runtime',
    resourceBase: { kind: 'directory', path: SKILL_DIR },
    invocation: { modelInvocable: true, userInvocable: true },
  })
}
