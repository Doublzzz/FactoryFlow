import assert from 'node:assert/strict';
import test from 'node:test';
import { ambiguousOrderPrefix, reviewIntake, reviewLine } from '../apps/web/src/intakeReview.ts';
const line = (quantity='1', price='1.005', amount=null, unit='件') => ({quantity, unit, source_unit_price:price, source_amount:amount});
test('round each line to cents before summing, with exact large decimals', () => {
 const r=reviewIntake([line(),line()],{printed_total_quantity:'2',printed_total_amount:'2.02'});
 assert.equal(r.amount.current,'2.02'); assert.equal(r.amount.status,'match');
 assert.equal(reviewIntake([line('9007199254740.123','0.01')],{}).quantity.current,'9007199254740.123');
});
test('missing values stay unknown; zero price remains a known zero', () => {
 assert.equal(reviewIntake([line('',null)],{}).quantity.current,null);
 assert.equal(reviewIntake([line('1','0')],{}).amount.current,'0.00');
 assert.equal(reviewIntake([],{}).amount.current,null);
});
test('partial prices cannot masquerade as a full document amount', () => {
 const r=reviewIntake([line(),line('1',null)],{printed_total_amount:'1.01'});
 assert.equal(r.amount.current,null); assert.equal(r.amount.knownLines,1); assert.equal(r.amount.status,'unknown');
});
test('separate printed evidence is required for a match', () => {
 const r=reviewIntake([line('2','3')],{});
 assert.equal(r.quantity.printed,null); assert.equal(r.quantity.status,'not_printed');
 assert.equal(r.printedLineCount,null);
});
test('compare printed counts unless two distinct units are present', () => {
 const printed = {printed_total_quantity: '2'};
 const unnamed = reviewIntake([line('1','1',null,''),line('1','1',null,null)], printed);
 assert.equal(unnamed.quantity.status, 'match');
 assert.equal(unnamed.unit, null);
 const partial = reviewIntake([line(), line('1','1',null,'')], printed);
 assert.equal(partial.quantity.status, 'match');
 assert.equal(partial.unit, null);
 assert.equal(reviewIntake([line(),line('1','1',null,'PCS')], printed).quantity.status, 'match');
 assert.equal(reviewIntake([line('1','1',null,'磅'),line('1','1',null,'lbs')], printed).quantity.status, 'match');
 assert.equal(reviewIntake([line(),line('1','1',null,'kg'),line('1','1',null,'')], printed).quantity.status, 'mixed_units');
});
test('identify the affected row and suggest only an exact positive integer without editing it', () => {
 const disputed = line('006', '0.315', '283.50');
 const rows = [line('8','2','16'), disputed];
 const review = reviewIntake(rows, {printed_total_quantity:'908',printed_total_amount:'299.50'});
 assert.deepEqual(review.amountMismatches, [{lineNumber:2, suggestedQuantity:'900', unit:'件'}]);
 assert.equal(disputed.quantity, '006');
 assert.deepEqual(reviewLine(disputed), ['ROW_AMOUNT_MISMATCH']);
 assert.deepEqual(reviewIntake([line('900','0.315','283.50')], {}).amountMismatches, []);
 for (const row of [line('4','3','11'), line('4','0','11'), line('4','3','0')]) {
   assert.equal(reviewIntake([row], {}).amountMismatches[0].suggestedQuantity, null);
 }
 assert.deepEqual(reviewIntake([line('1','1.005','1.01')], {}).amountMismatches, []);
});
test('differences and explicitly printed line counts are independent', () => {
 const r=reviewIntake([line('2','3')],{printed_total_quantity:'3',printed_total_amount:'8',printed_line_count:2});
 assert.equal(r.quantity.difference,'-1'); assert.equal(r.amount.difference,'-2.00');
 assert.equal(r.printedLineCount,2); assert.equal(r.lineCountMatches,false);
});
test('correcting numeric values resolves local amount conflicts', () => {
 assert.deepEqual(reviewLine(line('2','3','5')),['ROW_AMOUNT_MISMATCH']);
 assert.deepEqual(reviewLine(line('2','3','6')),[]);
 assert.deepEqual(reviewLine(line('1','1.005','1.01')),[]);
});
test('source amendment warning follows the row and clears after correction', () => {
 const amended={...line('', '0.86','559.00'),sourceReview:{quantity:'',reasons:['QUANTITY_AMENDED']}};
 const good=line('2','3','6');
 assert.deepEqual(reviewLine(amended),['QUANTITY_AMENDED']);
 assert.deepEqual(reviewLine({...amended,quantity:'650'}),[]);
 const moved=[good,amended].reverse();
 assert.deepEqual(moved.map(reviewLine),[['QUANTITY_AMENDED'],[]]);
 assert.deepEqual([good].map(reviewLine),[[]]);
});
test('printed decimals are compared exactly without rejecting trailing zeros', () => {
 const r=reviewIntake([line('2','3')],{printed_total_quantity:'2.0000',printed_total_amount:'6.000000'});
 assert.equal(r.quantity.status,'match'); assert.equal(r.amount.status,'match');
 assert.equal(reviewIntake([line('1','3')],{printed_total_amount:'3.001'}).amount.status,'mismatch');
 assert.equal(reviewIntake([line('1','3')],{printed_total_amount:'3.001'}).amount.difference,'-0.001');
});
test('flag a possible letter O or zero at an OCR prefix without rewriting the identifier', () => {
 for (const [reading, prefix] of [['RZ0123456', 'RZ0'], ['SO34012', 'SO'], ['po1234', 'po']]) {
   assert.equal(ambiguousOrderPrefix(reading, reading), prefix);
 }
 for (const value of ['12345678', 'SYN-PO-001', 'RZ0', 'PC3456789', '', undefined, null]) {
   assert.equal(ambiguousOrderPrefix(value, value ?? ''), null);
 }
 assert.equal(ambiguousOrderPrefix('RZ0123456', 'RZO123456'), null);
});
