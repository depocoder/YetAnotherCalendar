// jest-dom adds custom jest matchers for asserting on DOM nodes.
// allows you to do things like:
// expect(element).toHaveTextContent(/react/i)
// learn more: https://github.com/testing-library/jest-dom
import '@testing-library/jest-dom';

// Не открываем реальное сетевое соединение из jsdom. Тесты потока
// устанавливают свой управляемый WebSocket на время проверки.
window.WebSocket = undefined;
