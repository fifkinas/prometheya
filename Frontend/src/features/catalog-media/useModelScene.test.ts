import { MathUtils, PerspectiveCamera, Vector3 } from 'three';
import { describe, expect, it } from 'vitest';

import { turntableFit } from './useModelScene';

const FOV = 40;
/** The camera's home direction, as the scene stands it. */
const HOME = new Vector3(1, 0.6, 1).normalize();

/** The largest share of the glass any corner takes through a whole turn: 1 is the edge. */
function reach(size: Vector3, aspect: number): number {
    const fovV = MathUtils.degToRad(FOV);
    const fovH = 2 * Math.atan(Math.tan(fovV / 2) * aspect);
    const { distance, drop } = turntableFit(size, fovV, fovH);
    const camera = new PerspectiveCamera(FOV, aspect, 0.01, 100);
    const target = new Vector3(0, -drop, 0);
    let most = 0;
    for (let degree = 0; degree < 360; degree += 3) {
        const turn = MathUtils.degToRad(degree);
        camera.position.copy(target).addScaledVector(HOME, distance);
        camera.lookAt(target);
        camera.updateMatrixWorld();
        for (const x of [-0.5, 0.5])
            for (const y of [-0.5, 0.5])
                for (const z of [-0.5, 0.5]) {
                    const corner = new Vector3(x * size.x, y * size.y, z * size.z)
                        .applyAxisAngle(new Vector3(0, 1, 0), turn)
                        .project(camera);
                    most = Math.max(most, Math.abs(corner.x), Math.abs(corner.y));
                }
    }
    return most;
}

describe('turntableFit («Р-27x»)', () => {
    const shapes: [string, Vector3][] = [
        ['a long pack', new Vector3(0.46, 0.7, 1.91)],
        ['a square pack', new Vector3(0.75, 0.7, 1.1)],
        ['a tall pack', new Vector3(0.5, 1.5, 0.5)],
    ];
    const cells: [string, number][] = [
        ['the confirm card', 321 / 224],
        ['the whole glass', 938 / 447],
        ['the scan card', 209 / 278],
    ];

    it.each(
        shapes.flatMap(([shape, size]) =>
            cells.map(([cell, aspect]) => ({ shape, size, cell, aspect })),
        ),
    )('keeps every corner of $shape on $cell, and close to its edge', ({ size, aspect }) => {
        const most = reach(size, aspect);
        expect(most).toBeLessThan(1);
        expect(most).toBeGreaterThan(0.85);
    });
});
