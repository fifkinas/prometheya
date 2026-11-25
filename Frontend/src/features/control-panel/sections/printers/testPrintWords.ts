import type { TestPrintMode } from '@/api/staff.api';

/**
 * What the success line says came out («З-0»), so «відправлено» names the test
 * that was sent — three QR labels, one, or the plain pair — and not only the
 * device it went to.
 */
export function testPrintSent(mode: TestPrintMode | undefined, device: string): string {
    if (mode === 'ruler') return `Лінійку шрифтів (1 етикетка) відправлено на ${device}`;
    if (mode === 'native') return `Тест QR текстом (3 етикетки) відправлено на ${device}`;
    if (mode === 'bitmap') return `Тест QR растром (1 етикетка) відправлено на ${device}`;
    if (mode === 'picture') return `Наклейку малюнком (1 етикетка) відправлено на ${device}`;
    return `Тестову наклейку відправлено на ${device}`;
}
