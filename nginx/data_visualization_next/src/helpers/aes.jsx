// AES-CBC encryption for the WLAN provisioning payload, using the browser's
// native Web Crypto API instead of the (unmaintained since 2023) crypto-js
// package. The backend decrypts with PyCryptodome's `AES.new(key, AES.MODE_CBC, iv)`
// and strips PKCS7 padding by discarding unicode control characters
// (see `decrypt`/`remove_control_characters` in api/api.py) — Web Crypto's
// AES-CBC always applies PKCS7 padding, so the two sides round-trip exactly.

function hexToBytes(hex) {
  const bytes = new Uint8Array(hex.length / 2);
  for (let i = 0; i < bytes.length; i += 1) {
    bytes[i] = parseInt(hex.substr(i * 2, 2), 16);
  }
  return bytes;
}

function bytesToBase64(bytes) {
  let binary = '';
  bytes.forEach((b) => { binary += String.fromCharCode(b); });
  return window.btoa(binary);
}

// Encrypts `plaintext` with AES-CBC and returns a base64 string of the raw
// ciphertext — the exact format the backend's `decrypt()` expects.
export async function encryptAesCbcBase64(plaintext, keyHex, ivHex) {
  const keyBytes = hexToBytes(keyHex);
  const ivBytes = hexToBytes(ivHex);
  const cryptoKey = await window.crypto.subtle.importKey(
    'raw',
    keyBytes,
    { name: 'AES-CBC' },
    false,
    ['encrypt'],
  );
  const ciphertext = await window.crypto.subtle.encrypt(
    { name: 'AES-CBC', iv: ivBytes },
    cryptoKey,
    new TextEncoder().encode(plaintext),
  );
  return bytesToBase64(new Uint8Array(ciphertext));
}
