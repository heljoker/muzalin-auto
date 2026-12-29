export const devices = {
  switch: {id:'zg-wall-01', power:'battery', canRelay:false, role:'source'},
  near: {id:'zg-router-01', power:'mains', canRelay:true},
  far: {id:'zg-router-02', power:'mains', canRelay:true},
  lamp: {id:'zg-lamp-01', power:'mains', canRelay:false, role:'destination'},
};
export const links = [['switch','near'], ['near','lamp'], ['switch','far'], ['far','lamp']];
export const cuts = [0, 60, 135, 210, 300];
export function route(disabled = [], source = 'switch', destination = 'lamp') {
  const queue = [[source]];
  const seen = new Set(disabled);
  while (queue.length) {
    const path = queue.shift();
    const tail = path.at(-1);
    if (seen.has(tail)) continue;
    seen.add(tail);
    if (tail === destination) return path;
    if (tail !== source && (!devices[tail].canRelay || devices[tail].power !== 'mains')) continue;
    for (const [a,b] of links) {
      if (a === tail && !seen.has(b)) queue.push([...path,b]);
      if (b === tail && !seen.has(a)) queue.push([...path,a]);
    }
  }
  return null;
}
export function storyboard(frame) {
  if (!Number.isInteger(frame) || frame < 0 || frame >= cuts.at(-1)) throw new RangeError('frame');
  const shot = cuts.findIndex(end => frame < end) - 1;
  const retry = frame >= 226;
  const active = shot < 2 || (shot === 3 && !retry) ? null : route(shot === 3 ? ['near'] : []);
  const progress = active ? Math.min(1, Math.max(0, (frame-(shot===3?226:141))/(shot===3?46:49))) : 0;
  return {shot, active, progress, lampOn: frame < 190 || frame >= 272, broken: shot===3};
}
