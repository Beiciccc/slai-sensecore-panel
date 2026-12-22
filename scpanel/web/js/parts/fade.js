/* A list that is longer than its place says so: its last lines fade while there is more below. An element asks for it with `data-fade`. */

const seen = new WeakSet();
const look = (node) => node.toggleAttribute('data-more', node.scrollHeight - node.clientHeight - node.scrollTop > 3);

export function fades() {
  for (const node of document.querySelectorAll('[data-fade]')) {
    look(node);
    if (seen.has(node)) continue;
    seen.add(node);
    node.addEventListener('scroll', () => look(node), { passive: true });
  }
}
