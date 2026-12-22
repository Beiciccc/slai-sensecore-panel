/* How far back a page looks: the saved choice, unless the address asks for another one. A link can so open a page with the
 * range it was counted over, and the choice of the person is still there on the next visit. */

import { pref, setPref } from './prefs.js';
import { route, setArgs } from './router.js';

/** range('usage_days', 14, [7, 14, 30, 90], 'days'): the number to use. An address that asks for something between two
 *  choices gets the longer one, and one that asks for more than there is gets the longest. */
export function range(key, dflt, allowed, arg = 'hours') {
  const n = Number(route.args[arg]);
  return n > 0 ? allowed.find((x) => x >= n) || allowed[allowed.length - 1] : pref(key, dflt, allowed);
}

/** Did the address ask for more than the page can show? */
export const beyond = (allowed, arg = 'hours') => Number(route.args[arg]) > allowed[allowed.length - 1];

/** The person chooses: that is saved, and the address asks for nothing any more. */
export function setRange(key, n, arg = 'hours') {
  setPref(key, n);
  if (route.args[arg] !== undefined) setArgs({ [arg]: null }, true);
}
