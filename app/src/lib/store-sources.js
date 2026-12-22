/**
 * A turned-off connection needs no attention while another one imports the same store.
 * With none importing, all of them are shown, because then no new reports arrive.
 * @template {{enabled:boolean}} T
 * @param {T[]} sources
 * @returns {{shown:T[], off:T[]}}
 */
export function splitSources(sources) {
  const on = sources.filter(source => source.enabled);
  return on.length ? { shown: on, off: sources.filter(source => !source.enabled) } : { shown: sources, off: [] };
}
