// Cifra dos dados do painel antifraude da Tchucoo (dados pessoais de clientes: só senha forte). Usa só o WebCrypto do Node (mesma API do navegador).
//   node cripto.mjs senha                      cria chave.json (você digita a senha; ela não é gravada)
//   node cripto.mjs janela                     o mesmo, numa caixa de diálogo do macOS
//   node cripto.mjs cifrar dados.json saida    cifra com a chave pública (não precisa de senha)
import { webcrypto as wc } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const AQUI = dirname(fileURLToPath(import.meta.url));
const CHAVE = process.env.CHAVE_ARQUIVO || join(AQUI, 'chave.json');
const ITER = 600000;
const MIN = 12;
const FORTE = 12;
const b64 = b => Buffer.from(b).toString('base64');
const enc = new TextEncoder();

function perguntar(rotulo) {
  return new Promise((ok, falha) => {
    const e = process.stdin;
    if (!e.isTTY) return falha(new Error('rode no Terminal'));
    process.stdout.write(rotulo);
    let s = '';
    e.setRawMode(true); e.resume(); e.setEncoding('utf8');
    const ler = t => {
      for (const c of t) {
        if (c === '\r' || c === '\n') { e.setRawMode(false); e.pause(); e.off('data', ler); process.stdout.write('\n'); return ok(s); }
        if (c === '\u0003') { e.setRawMode(false); process.exit(1); }
        if (c === '\u007f') s = s.slice(0, -1); else s += c;
      }
    };
    e.on('data', ler);
  });
}

/* Caixa nativa do macOS com o texto escondido. Cancelar encerra sem gravar nada. */
function caixa(texto, { senha = true, botao = 'OK' } = {}) {
  const t = texto.replace(/["\\]/g, '');
  const campo = senha ? 'default answer "" with hidden answer ' : '';
  try {
    return execFileSync('osascript', ['-e', 'activate', '-e', `set r to display dialog "${t}" ${campo}with title "Painel antifraude Tchucoo" buttons {"Cancelar", "${botao}"} default button "${botao}" cancel button "Cancelar" giving up after 540`,
      '-e', 'if gave up of r then error number -128', '-e', senha ? 'return text returned of r' : 'return "ok"'], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).replace(/\n$/, '');
  } catch (e) { console.log('Cancelado. Nada foi gravado.'); process.exit(1); }
}

export async function criarChave(senha, arquivo = CHAVE) {
  const par = await wc.subtle.generateKey({ name: 'RSA-OAEP', modulusLength: 3072, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' }, true, ['encrypt', 'decrypt']);
  const salt = wc.getRandomValues(new Uint8Array(16)), iv = wc.getRandomValues(new Uint8Array(12));
  const base = await wc.subtle.importKey('raw', enc.encode(senha), 'PBKDF2', false, ['deriveKey']);
  const aes = await wc.subtle.deriveKey({ name: 'PBKDF2', salt, iterations: ITER, hash: 'SHA-256' }, base, { name: 'AES-GCM', length: 256 }, false, ['encrypt']);
  const priv = await wc.subtle.encrypt({ name: 'AES-GCM', iv }, aes, await wc.subtle.exportKey('pkcs8', par.privateKey));
  const forte = senha.length >= FORTE && /\D/.test(senha); // só com senha forte o gerador inclui nome, telefone e e-mail
  writeFileSync(arquivo, JSON.stringify({ v: 1, forte, pub: await wc.subtle.exportKey('jwk', par.publicKey), priv: { salt: b64(salt), iv: b64(iv), iter: ITER, data: b64(priv) } }));
}

export async function cifrar(entrada, saida, arquivo = CHAVE) {
  const chave = JSON.parse(readFileSync(arquivo, 'utf8'));
  const pub = await wc.subtle.importKey('jwk', chave.pub, { name: 'RSA-OAEP', hash: 'SHA-256' }, false, ['encrypt']);
  const aes = await wc.subtle.generateKey({ name: 'AES-GCM', length: 256 }, true, ['encrypt']);
  const iv = wc.getRandomValues(new Uint8Array(12));
  const dados = await wc.subtle.encrypt({ name: 'AES-GCM', iv }, aes, gzipSync(readFileSync(entrada), { level: 9 }));
  const k = await wc.subtle.encrypt({ name: 'RSA-OAEP' }, pub, await wc.subtle.exportKey('raw', aes));
  writeFileSync(saida, JSON.stringify({ v: 1, k: b64(k), iv: b64(iv), data: b64(dados) }));
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const [cmd, a, b] = process.argv.slice(2);
  if (cmd === 'senha') {
    console.log('Defina a senha do painel antifraude. Ela não aparece na tela.');
    const s1 = await perguntar('Senha: ');
    if (s1.length < MIN || !/\D/.test(s1)) { console.log(`Fraca demais: use ao menos ${MIN} caracteres, com letras. Nada foi gravado.`); process.exit(1); }
    if (s1 !== await perguntar('Repita: ')) { console.log('As senhas não conferem. Nada foi gravado.'); process.exit(1); }
    if (s1.length < FORTE) {
      console.log('\nAtenção: como o repositório é público, uma senha curta pode ser descoberta por tentativa');
      console.log('em pouco tempo por quem baixar os dados cifrados. Uma frase com ' + FORTE + '+ caracteres resolve.');
      console.log('Com senha curta, nome, telefone e e-mail dos leads ficam fora do painel.');
      if ((await perguntar('Para usar mesmo assim, digite sim (não aparece na tela): ')).trim().toLowerCase() !== 'sim') { console.log('Nada foi gravado.'); process.exit(1); }
    }
    await criarChave(s1);
    console.log('Pronto: chave.json criado. Guarde a senha, ela não fica salva em lugar nenhum.');
  } else if (cmd === 'janela') {
    let aviso = '';
    for (;;) {
      const s1 = caixa(aviso + `Digite a nova senha do painel antifraude (${FORTE}+ caracteres, com letras):`);
      if (s1.length < MIN || !/\D/.test(s1)) { aviso = `Use ao menos ${MIN} caracteres, com letras. `; continue; }
      if (s1 !== caixa('Repita a senha:')) { aviso = 'As senhas não conferiram. '; continue; }
      if (s1.length < FORTE) caixa('Senha curta: como o repositório é público, ela pode ser descoberta por tentativa por quem baixar os dados cifrados. Com ela, nome, telefone e e-mail dos leads ficam fora do painel.', { senha: false, botao: 'Usar mesmo assim' });
      await criarChave(s1);
      break;
    }
    console.log('chave.json criado.');
  } else if (cmd === 'cifrar' && a && b) {
    await cifrar(a, b);
    console.log('cifrado:', b);
  } else {
    console.log('uso: node cripto.mjs senha | node cripto.mjs cifrar <dados.json> <saida>');
    process.exit(1);
  }
}
