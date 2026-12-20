// jest-dom adds custom jest matchers for asserting on DOM nodes.
// allows you to do things like:
// expect(element).toHaveTextContent(/react/i)
// learn more: https://github.com/testing-library/jest-dom
import '@testing-library/jest-dom';
import { TextEncoder } from 'util';

// React Router 7 uses the browser TextEncoder missing in jsdom 16.
window.TextEncoder ??= TextEncoder;

// Не открываем реальное сетевое соединение из jsdom. Тесты потока
// устанавливают свой управляемый WebSocket на время проверки.
window.WebSocket = undefined;
