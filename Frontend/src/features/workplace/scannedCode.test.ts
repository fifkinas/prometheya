import { describe, expect, it } from 'vitest';

import {
    CODE_RULE,
    SCANNED_A_LOGIN,
    SCANNED_A_UNIT,
    SCANNED_A_TABLE,
    SCANNED_NOTHING,
    SERIAL_RULE,
    readSerial,
    readTableCode,
} from './scannedCode';

describe('readTableCode', () => {
    it('takes the code out of a sticker link on any host', () => {
        expect(readTableCode('https://svarog.net.ua/w/s4_8')).toEqual({ code: 's4_8' });
        expect(readTableCode('http://192.168.0.109/w/w1_3/')).toEqual({ code: 'w1_3' });
        expect(readTableCode('https://example.org/w/A1_1')).toEqual({ code: 'a1_1' });
    });

    it('takes a bare code, lower-cased', () => {
        expect(readTableCode('s4_8')).toEqual({ code: 's4_8' });
        expect(readTableCode('  S4_8 ')).toEqual({ code: 's4_8' });
    });

    it('names a unit label as a unit label', () => {
        expect(readTableCode('0000012345')).toEqual({ refusal: SCANNED_A_UNIT });
    });

    it('takes only the id out of a table screen code («СК-23»), on any host', () => {
        expect(readTableCode('https://svarog.net.ua/?session=Ab3_d-Ef9hIj')).toEqual({
            session: 'Ab3_d-Ef9hIj',
        });
        expect(readTableCode('https://evil.example/x?session=abcdefgh')).toEqual({
            session: 'abcdefgh',
        });
    });

    it('refuses a session id that is not the shape a station mints', () => {
        expect(readTableCode('https://svarog.net.ua/?session=abc')).toEqual({
            refusal: SCANNED_NOTHING,
        });
        expect(readTableCode('https://svarog.net.ua/?session=%3Cscript%3E1234')).toEqual({
            refusal: SCANNED_NOTHING,
        });
    });

    it('refuses anything else without opening it', () => {
        expect(readTableCode('https://evil.example/login')).toEqual({ refusal: SCANNED_NOTHING });
        expect(readTableCode('https://svarog.net.ua/w/s4-8')).toEqual({ refusal: SCANNED_NOTHING });
        expect(readTableCode('javascript:alert(1)')).toEqual({ refusal: SCANNED_NOTHING });
        expect(readTableCode('WIFI:S:plant;T:WPA;P:x;;')).toEqual({ refusal: SCANNED_NOTHING });
        expect(readTableCode('')).toEqual({ refusal: SCANNED_NOTHING });
    });

    it('answers a typed mistake with the code rule', () => {
        expect(readTableCode('s4-8', true)).toEqual({ refusal: CODE_RULE });
        expect(readTableCode('', true)).toEqual({ refusal: CODE_RULE });
        expect(readTableCode('a_very_long_code_indeed', true)).toEqual({ refusal: CODE_RULE });
    });

    it('takes a pasted sticker link in the code field', () => {
        expect(readTableCode('https://svarog.net.ua/w/p1_1', true)).toEqual({ code: 'p1_1' });
    });
});

describe('readSerial', () => {
    it('takes ten digits, typed with spaces or scanned bare', () => {
        expect(readSerial('0000012345')).toEqual({ serial: '0000012345' });
        expect(readSerial(' 00000 12345 ')).toEqual({ serial: '0000012345' });
    });

    it('pads the short number a person reads off the label («З-12»)', () => {
        expect(readSerial('2808')).toEqual({ serial: '0000002808' });
        expect(readSerial('№ 2808')).toEqual({ serial: '0000002808' });
        expect(readSerial('12345')).toEqual({ serial: '0000012345' });
    });

    it('names a table sticker and the login QR for what they are', () => {
        expect(readSerial('https://svarog.net.ua/w/s4_8')).toEqual({ refusal: SCANNED_A_TABLE });
        expect(readSerial('https://svarog.net.ua/cabinet?session=abc')).toEqual({
            refusal: SCANNED_A_LOGIN,
        });
    });

    it('refuses anything else with the serial rule', () => {
        expect(readSerial('')).toEqual({ refusal: SERIAL_RULE });
        expect(readSerial('12345678901')).toEqual({ refusal: SERIAL_RULE });
        expect(readSerial('28a8')).toEqual({ refusal: SERIAL_RULE });
        expect(readSerial('https://evil.example/0000012345')).toEqual({ refusal: SERIAL_RULE });
    });
});
