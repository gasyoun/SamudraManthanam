const {readFileSync} = require('node:fs');
const {resolve} = require('node:path');
const {createHash} = require('node:crypto');
const vm = require('node:vm');
const assert = require('node:assert/strict');

function load(file) {
    const src = readFileSync(file, 'utf8').replace(/^import \* as off from .*;$/m, '');
    const off = new Proxy({}, {get() { throw new Error('render should not touch worker'); }});
    const window = {addEventListener() {}};
    const context = vm.createContext({window, off});
    vm.runInContext(src, context, {filename: file});
    vm.runInContext("_sourceMap = {2: {title: 'Śruti <text>', slug: 'reader/द'}, 1: {title: 'Русский & text'}}", context);
    return window.SamudraOffline.renderHtml;
}

const query = 'dharma dhar ŚRUTI śruti <tag> & A+B\nधर्म русский';
const variants = [
    'dharmapati dharma dhar Śruti śruti <tag> & A+B धर्म русский ',
    'नमः धर्म । dharma &quot; <tag> ŚRUTI धर्म > A+B русский',
    'prefix &amp; & "Escape" <unsafe> dhar Śruti धर्म',
];
const rows = Array.from({length: 2000}, (_, i) => ({
    source_id: [2, 1, 19][i % 3], line_num: i + 1,
    link_id: i % 5 ? '' : 'refs <&>',
    line_text: variants[i % variants.length].repeat(2) + (i % 37),
}));
const testCases = [
    [query, rows, {timeout: true}],
    ['dh dharma dharma\n< &', rows.slice(0, 24), {}],
    ['α', [{source_id: 1, line_num: 7, line_text: ''}], {}],
    ['', [], {}],
];
const hash = text => createHash('sha256').update(text).digest('hex');
const file = resolve(__dirname, '../static/scripts/offline-search-bridge.js');
if (require.main === module) {
    const render = load(file);
    const expected = [
        "2ab74f270b564881d4fac281401b835bc4cc2d80f4941fd05af9b22542238885",
        "4af84b0f73421ffbf89265875a178c27ecb5e27311d58e44d130c1d91041431a",
        "ab35aad8f9061d72af0eeca7b1ccd8aa7c378c37a3361640f4fce44892f18aec",
        "35e6d29afb9b007c12c0e30936f3a51ec8498f614ee935396b509e6270e6f381"
    ];
    testCases.forEach((args, i) => {
        const text = render(...args);
        assert.equal(hash(text), expected[i]);
        assert.equal(render(...args), text);
    });
}
module.exports = {load, testCases, hash, file};
