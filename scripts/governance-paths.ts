/**
 * 机器契约中的目录路径与任务状态。
 *
 * 目录名、归档子目录和 `status` 枚举值是门禁、Skill 与文档共用的标识符，
 * 只在这里定义一次；改名时改动本模块，其他门禁不得各自复制。
 * 文档正文、任务标题和描述性文件名仍使用中文，不受此处约束。
 */

/** 外部原始材料目录；其中的 Markdown 不属于维护中的文档语料。 */
export const DEV_INPUTS = 'dev-inputs'

/** 任务根目录。 */
export const DEV_TASKS = 'dev-tasks'

/** 活跃任务所在目录。 */
export const ACTIVE = 'active'

/** 终态任务所在的归档目录。 */
export const ARCHIVE = 'archive'

/** `delivered` 状态值，同时用作归档子目录名。 */
export const DELIVERED = 'delivered'

/** `abandoned` 状态值，同时用作归档子目录名。 */
export const ABANDONED = 'abandoned'

/** `superseded` 状态值，同时用作归档子目录名。 */
export const SUPERSEDED = 'superseded'

/** 全部终态状态值。 */
export const TERMINAL_STATUSES = [DELIVERED, ABANDONED, SUPERSEDED] as const

/** 任务目录（相对任务根）到 `status` 值的映射；两者必须一致。 */
export const STATUS_BY_TASK_DIRECTORY: ReadonlyMap<string, string> = new Map([
  [ACTIVE, ACTIVE],
  [`${ARCHIVE}/${DELIVERED}`, DELIVERED],
  [`${ARCHIVE}/${ABANDONED}`, ABANDONED],
  [`${ARCHIVE}/${SUPERSEDED}`, SUPERSEDED],
])

/** 全部合法的任务状态值。 */
export const TASK_STATUSES: ReadonlySet<string> = new Set(STATUS_BY_TASK_DIRECTORY.values())

/**
 * 判断仓库相对路径是否位于原始输入目录。
 * @param relativePath - 仓库相对路径，正反斜杠均可。
 * @returns 该路径是否属于 `dev-inputs/` 及其子路径。
 */
export function isDevInputsPath(relativePath: string): boolean {
  const path = relativePath.replaceAll('\\', '/')
  return path === DEV_INPUTS || path.startsWith(`${DEV_INPUTS}/`)
}

/** 不参与维护语料检查的路径前缀：第三方来源、冻结 Note 与原始输入。 */
export const UNMAINTAINED_PATH_PREFIXES = [
  'vendor/',
  '.agents/notes/archived/',
  `${DEV_INPUTS}/`,
] as const
