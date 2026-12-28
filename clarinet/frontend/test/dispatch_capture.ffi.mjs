let captured = [];
export function reset() { captured = []; return undefined; }
export function count() { return captured.length; }
export function at(index) { return captured[index]; }
export function push(msg) { captured.push(msg); return undefined; }
