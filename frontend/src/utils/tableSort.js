/**
 * Shared client-side filtering & sorting utilities for all GlideStack inquiry list tables.
 * Supports nested dot-paths (e.g. "target.vm_name", "partitions.length"),
 * numeric values, booleans, arrays, objects, and Korean/English natural strings.
 */

export function getNestedValue(item, path) {
  if (!item || !path) return undefined
  return path.split('.').reduce((acc, part) => {
    if (acc === null || acc === undefined) return undefined
    return acc[part]
  }, item)
}

const ISO_DATETIME_RE = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}/

function normalizeSortValue(val) {
  if (val === null || val === undefined || val === '') return null
  if (typeof val === 'number') return Number.isNaN(val) ? null : val
  if (typeof val === 'boolean') return val ? 1 : 0
  if (Array.isArray(val)) return val.join(', ')
  if (typeof val === 'object') return JSON.stringify(val)
  const str = String(val)
  if (ISO_DATETIME_RE.test(str)) {
    const parsed = Date.parse(str)
    if (!Number.isNaN(parsed)) return parsed
  }
  return str
}

function collectSearchText(val, depth = 0) {
  if (val === null || val === undefined || depth > 4) return ''
  if (typeof val === 'string' || typeof val === 'number' || typeof val === 'boolean') {
    return String(val)
  }
  if (Array.isArray(val)) {
    return val.map((v) => collectSearchText(v, depth + 1)).join(' ')
  }
  if (typeof val === 'object') {
    return Object.values(val)
      .map((v) => collectSearchText(v, depth + 1))
      .join(' ')
  }
  return ''
}

export function filterItems(items, query = '', selectValue = 'ALL', selectField = '') {
  const list = Array.isArray(items) ? items : []
  const q = String(query || '').trim().toLowerCase()
  const hasSelect = Boolean(selectField) && selectValue !== '' && selectValue !== 'ALL' && selectValue !== null && selectValue !== undefined
  if (!q && !hasSelect) {
    return list
  }
  const tokens = q ? q.split(/\s+/).filter(Boolean) : []
  const targetSel = String(selectValue).toLowerCase()

  return list.filter((item) => {
    if (hasSelect) {
      const rawVal = getNestedValue(item, selectField)
      if (Array.isArray(rawVal)) {
        const matched = rawVal.some((v) => String(v).toLowerCase() === targetSel)
        if (!matched) return false
      } else if (String(rawVal ?? '').toLowerCase() !== targetSel) {
        return false
      }
    }
    if (tokens.length > 0) {
      const haystack = collectSearchText(item).toLowerCase()
      return tokens.every((tok) => haystack.includes(tok))
    }
    return true
  })
}

export function sortItems(items, field, dir) {
  const list = Array.isArray(items) ? items : []
  if (!field || (dir !== 'asc' && dir !== 'desc')) {
    return list
  }
  const factor = dir === 'asc' ? 1 : -1
  return [...list].sort((a, b) => {
    const va = normalizeSortValue(getNestedValue(a, field))
    const vb = normalizeSortValue(getNestedValue(b, field))

    if (va === null && vb === null) return 0
    if (va === null) return 1
    if (vb === null) return -1

    if (typeof va === 'number' && typeof vb === 'number') {
      return (va - vb) * factor
    }
    return String(va).localeCompare(String(vb), 'ko', { numeric: true, sensitivity: 'base' }) * factor
  })
}

export function toggleSort(sortState, field) {
  if (sortState.field !== field) {
    sortState.field = field
    sortState.dir = 'asc'
  } else if (sortState.dir === 'asc') {
    sortState.dir = 'desc'
  } else if (sortState.dir === 'desc') {
    sortState.field = ''
    sortState.dir = ''
  } else {
    sortState.dir = 'asc'
  }
}
