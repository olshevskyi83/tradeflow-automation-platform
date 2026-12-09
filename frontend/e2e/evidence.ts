/**
 * Run-specific browser evidence paths.
 *
 * When PLAYWRIGHT_EVIDENCE_RUN_DIR is set, screenshots and axe output are written beneath that
 * directory so a regression run never overwrites sealed historical evidence. Without the variable
 * the historical phase paths are used (legacy behaviour retained for traceability).
 */
import { mkdirSync } from 'node:fs'
import { dirname } from 'node:path'

const runDir = process.env.PLAYWRIGHT_EVIDENCE_RUN_DIR

export function evidencePath(relative: string): string {
  const target = runDir ? `${runDir}/${relative}` : `../evidence/${relative}`
  mkdirSync(dirname(target), { recursive: true })
  return target
}

export function screenshotPath(phase: string, name: string): string {
  return evidencePath(`screenshots/${phase}/${name}.png`)
}

export function axePath(fileName: string): string {
  return evidencePath(`axe/${fileName}`)
}

export function jsonPath(fileName: string): string {
  return evidencePath(fileName)
}
