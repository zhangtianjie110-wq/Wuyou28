'use strict';
// One palette for result labels throughout the site and exported plan images.
window.ResultTraits = (() => {
  const colors = Object.freeze({red:'#f53f3f',blue:'#165dff'});
  const color = character => '大双'.includes(character) ? 'red' : 'blue';
  const matches = value => /^(?:[大小单双]|[大小][单双])$/.test(String(value));
  const names = ['大','小','单','双','大单','大双','小单','小双'];
  const ordered = items => [...items].sort((a,b) => {
    const rank = item => {const index = names.indexOf(item.name);return index < 0 ? names.length : index;};
    return rank(a) - rank(b);
  });
  const render = (value, className = '') => matches(value) ? `<span class="result-traits ${className}">${Array.from(String(value), character => `<span class="result-trait ${color(character)}">${character}</span>`).join('')}</span>` : '';
  const renderSolid = (value, className = '') => matches(value) ? `<span class="result-trait-solid ${className} ${color(String(value)[0])}">${value}</span>` : '';
  return {matches, render, renderSolid, ordered, color, colors};
})();
