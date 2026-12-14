// Desktop adapter. The static build links the worker adapter at the same module path.
export const web = false
export const device = null
export const exchange = (path, options) => fetch(path, options)
