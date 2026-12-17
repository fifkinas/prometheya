import { describe, expect, it } from 'vitest';

import {
    digitsOnly,
    emailError,
    firstError,
    fullNameError,
    normalizePhone,
    phoneError,
    uniqueCodeError,
} from './validators';

describe('normalizePhone', () => {
    it('accepts the three ways a Ukrainian number gets written', () => {
        // The same handset, pasted out of a messenger, dictated, or typed the
        // way it is written on a business card.
        for (const written of ['+380666600007', '380666600007', '0666600007', '666600007']) {
            expect(normalizePhone(written)).toBe('+380666600007');
        }
    });

    it('survives the punctuation people paste with', () => {
        expect(normalizePhone('+38 (066) 660-00-07')).toBe('+380666600007');
    });

    it('leaves an empty field empty rather than inventing a prefix', () => {
        // A worker with no phone is an ordinary worker; «+380» alone in the
        // database is a number that looks entered and dials nowhere.
        expect(normalizePhone('')).toBe('');
        expect(normalizePhone('   ')).toBe('');
    });

    it('does not carry more digits than a number has', () => {
        expect(normalizePhone('+3806666000079999')).toBe('+380666600007');
    });
});

describe('phoneError', () => {
    it('says nothing about an empty field', () => {
        expect(phoneError('')).toBeNull();
    });

    it('accepts a full number in any of its spellings', () => {
        expect(phoneError('+380666600007')).toBeNull();
        expect(phoneError('0666600007')).toBeNull();
    });

    it('counts what is missing rather than calling the number wrong', () => {
        expect(phoneError('+38066660')).toBe('Введіть 9 цифр після +380 - зараз 5');
    });

    it('counts a digit too many the same way, instead of dropping it', () => {
        // `normalizePhone` truncates, and for a while the field asked IT
        // whether the number was long enough — so a tenth digit was silently
        // thrown away on screen and then refused by the server, which counts
        // every digit typed. One rule, one count, both sides.
        expect(phoneError('+3806666000079')).toBe('Введіть 9 цифр після +380 - зараз 10');
    });

    it('disposes of the letter that started all of this', () => {
        // «+380666600007a» was accepted and STORED as typed (owner,
        // 27.08.2026). The repair is not a refusal — the number underneath is
        // perfectly good — it is that the field normalises before it saves, so
        // what lands in the database is dialable.
        expect(phoneError('+380666600007a')).toBeNull();
        expect(normalizePhone('+380666600007a')).toBe('+380666600007');
    });

    it('refuses a field with no number in it at all', () => {
        expect(phoneError('телефон')).toBe('Телефон складається з цифр');
    });
});

describe('emailError', () => {
    it('says nothing about an empty field', () => {
        expect(emailError('')).toBeNull();
    });

    it('accepts an ordinary address', () => {
        expect(emailError('ivan@example.com')).toBeNull();
        expect(emailError('i.petrenko+work@prometheya.com.ua')).toBeNull();
    });

    it('names the shape rather than declaring the address invalid', () => {
        expect(emailError('ivan')).toBe('Пошта має виглядати як ivan@example.com');
        expect(emailError('ivan@example')).toBe('Пошта має виглядати як ivan@example.com');
        expect(emailError('ivan @example.com')).toBe('Пошта має виглядати як ivan@example.com');
    });
});

describe('fullNameError', () => {
    it('accepts two words, because half the plant has no patronymic on file', () => {
        expect(fullNameError('Іваненко Іван')).toBeNull();
        expect(fullNameError('Іваненко Іван Іванович')).toBeNull();
    });

    it('refuses one word — the roster sorts by surname', () => {
        expect(fullNameError('Іваненко')).toBe('Вкажіть прізвище та ім’я працівника');
    });

    it('is not fooled by spaces', () => {
        expect(fullNameError('   ')).toBe('Вкажіть прізвище та ім’я працівника');
        expect(fullNameError('  Іваненко   Іван  ')).toBeNull();
    });
});

describe('uniqueCodeError', () => {
    it('accepts digits and refuses anything else', () => {
        expect(uniqueCodeError('001')).toBeNull();
        expect(uniqueCodeError('12a')).toBe('Табельний номер має складатися лише з цифр');
        expect(uniqueCodeError('000')).toBe('Табельний номер має бути більшим за нуль');
    });

    it('insists there is one — it is how a worker signs in', () => {
        expect(uniqueCodeError('')).toBe('Вкажіть табельний номер');
    });
});

describe('digitsOnly', () => {
    it('strips as it is typed rather than refusing afterwards', () => {
        expect(digitsOnly('12a3-4')).toBe('1234');
    });
});

describe('firstError', () => {
    it('answers with the first thing wrong, and null when nothing is', () => {
        expect(firstError(null, 'друге', 'третє')).toBe('друге');
        expect(firstError(null, null)).toBeNull();
    });
});
