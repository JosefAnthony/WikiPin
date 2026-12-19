window.t = function translate(text, variables) {
  const catalog = window.TM_I18N || {};
  let result = Object.prototype.hasOwnProperty.call(catalog, text) ? catalog[text] : text;
  if (variables) {
    result = result.replace(/\{(\w+)\}/g, (match, key) =>
      Object.prototype.hasOwnProperty.call(variables, key) ? String(variables[key]) : match
    );
  }
  return result;
};
