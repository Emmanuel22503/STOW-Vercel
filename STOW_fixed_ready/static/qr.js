/* Minimal pure-JS QR Code SVG generator (ISO/IEC 18004 Byte Mode, ECC-L, Versions 1-6)
   Zero external dependencies, CSP-safe for offline & thermal waybill printing. */
(function (global) {
  "use strict";

  // Version capacities for Byte mode, ECC Level L: [version, size, dataCodewords, ecCodewords, alignmentCenters]
  var VERSIONS = [
    [1, 21, 19, 7, []],
    [2, 25, 34, 10, [6, 18]],
    [3, 29, 55, 15, [6, 22]],
    [4, 33, 80, 20, [6, 26]],
    [5, 37, 108, 26, [6, 30]],
    [6, 41, 136, 18, [6, 34]] // v6 has 2 blocks of (68 data, 18 ec)
  ];

  // GF(256) with primitive polynomial 0x11D
  var EXP = new Uint8Array(512);
  var LOG = new Uint8Array(256);
  (function initGF() {
    var x = 1;
    for (var i = 0; i < 255; i++) {
      EXP[i] = x;
      LOG[x] = i;
      x <<= 1;
      if (x & 0x100) x ^= 0x11d;
    }
    for (var j = 255; j < 512; j++) {
      EXP[j] = EXP[j - 255];
    }
  })();

  function gfMul(a, b) {
    if (a === 0 || b === 0) return 0;
    return EXP[LOG[a] + LOG[b]];
  }

  function rsGenerator(degree) {
    var poly = [1];
    for (var i = 0; i < degree; i++) {
      var next = new Array(poly.length + 1).fill(0);
      var factor = EXP[i];
      for (var j = 0; j < poly.length; j++) {
        next[j] ^= poly[j];
        next[j + 1] ^= gfMul(poly[j], factor);
      }
      poly = next;
    }
    return poly;
  }

  function rsRemainder(data, ecCount) {
    var gen = rsGenerator(ecCount);
    var rem = new Uint8Array(ecCount);
    for (var i = 0; i < data.length; i++) {
      var factor = data[i] ^ rem[0];
      for (var j = 0; j < ecCount - 1; j++) {
        rem[j] = rem[j + 1] ^ gfMul(gen[j + 1], factor);
      }
      rem[ecCount - 1] = gfMul(gen[ecCount], factor);
    }
    return rem;
  }

  function toUtf8Bytes(text) {
    var str = String(text || "");
    var out = [];
    for (var i = 0; i < str.length; i++) {
      var c = str.charCodeAt(i);
      if (c < 0x80) {
        out.push(c);
      } else if (c < 0x800) {
        out.push(0xc0 | (c >> 6), 0x80 | (c & 0x3f));
      } else {
        out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 0x3f), 0x80 | (c & 0x3f));
      }
    }
    return out;
  }

  function encodeData(bytes, totalDataCodewords) {
    var bits = [];
    function pushBits(val, len) {
      for (var i = len - 1; i >= 0; i--) {
        bits.push((val >>> i) & 1);
      }
    }
    // Mode indicator: Byte (0100)
    pushBits(0x4, 4);
    // Character count (8 bits for versions 1-9)
    pushBits(bytes.length, 8);
    for (var i = 0; i < bytes.length; i++) {
      pushBits(bytes[i], 8);
    }
    var maxBits = totalDataCodewords * 8;
    // Terminator (up to 4 zeros)
    for (var t = 0; t < 4 && bits.length < maxBits; t++) {
      bits.push(0);
    }
    while (bits.length % 8 !== 0) bits.push(0);
    var codewords = [];
    for (var b = 0; b < bits.length; b += 8) {
      var val = 0;
      for (var k = 0; k < 8; k++) val = (val << 1) | bits[b + k];
      codewords.push(val);
    }
    var padIdx = 0;
    while (codewords.length < totalDataCodewords) {
      codewords.push(padIdx % 2 === 0 ? 0xec : 0x11);
      padIdx++;
    }
    return codewords;
  }

  function buildMatrix(text) {
    var bytes = toUtf8Bytes(text);
    var verSpec = null;
    for (var i = 0; i < VERSIONS.length; i++) {
      if (bytes.length + 2 <= VERSIONS[i][2]) {
        verSpec = VERSIONS[i];
        break;
      }
    }
    if (!verSpec) {
      // Truncate cleanly if unusually long
      verSpec = VERSIONS[VERSIONS.length - 1];
      bytes = bytes.slice(0, verSpec[2] - 2);
    }

    var version = verSpec[0];
    var size = verSpec[1];
    var totalData = verSpec[2];
    var ecPerBlock = verSpec[3];
    var align = verSpec[4];

    var dataCw = encodeData(bytes, totalData);
    var blocks = version === 6 ? 2 : 1;
    var blockDataLen = totalData / blocks;
    var dataBlocks = [];
    var ecBlocks = [];
    for (var b = 0; b < blocks; b++) {
      var slice = dataCw.slice(b * blockDataLen, (b + 1) * blockDataLen);
      dataBlocks.push(slice);
      ecBlocks.push(rsRemainder(slice, ecPerBlock));
    }

    var finalCodewords = [];
    for (var d = 0; d < blockDataLen; d++) {
      for (var b1 = 0; b1 < blocks; b1++) finalCodewords.push(dataBlocks[b1][d]);
    }
    for (var e = 0; e < ecPerBlock; e++) {
      for (var b2 = 0; b2 < blocks; b2++) finalCodewords.push(ecBlocks[b2][e]);
    }

    var mat = [];
    var isFunc = [];
    for (var r = 0; r < size; r++) {
      mat.push(new Uint8Array(size));
      isFunc.push(new Uint8Array(size));
    }

    function setFunc(r, c, dark) {
      if (r < 0 || c < 0 || r >= size || c >= size) return;
      mat[r][c] = dark ? 1 : 0;
      isFunc[r][c] = 1;
    }

    function drawFinder(top, left) {
      for (var dr = -1; dr <= 7; dr++) {
        for (var dc = -1; dc <= 7; dc++) {
          var rr = top + dr;
          var cc = left + dc;
          if (rr < 0 || cc < 0 || rr >= size || cc >= size) continue;
          var dark =
            dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6 &&
            (dr === 0 || dr === 6 || dc === 0 || dc === 6 || (dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4));
          setFunc(rr, cc, dark);
        }
      }
    }

    drawFinder(0, 0);
    drawFinder(0, size - 7);
    drawFinder(size - 7, 0);

    // Alignment patterns
    for (var ai = 0; ai < align.length; ai++) {
      for (var aj = 0; aj < align.length; aj++) {
        var ar = align[ai];
        var ac = align[aj];
        if (isFunc[ar][ac]) continue;
        for (var dr2 = -2; dr2 <= 2; dr2++) {
          for (var dc2 = -2; dc2 <= 2; dc2++) {
            var dist = Math.max(Math.abs(dr2), Math.abs(dc2));
            setFunc(ar + dr2, ac + dc2, dist !== 1);
          }
        }
      }
    }

    // Timing patterns
    for (var t = 8; t < size - 8; t++) {
      if (!isFunc[6][t]) setFunc(6, t, t % 2 === 0);
      if (!isFunc[t][6]) setFunc(t, 6, t % 2 === 0);
    }

    // Reserve format info & dark module
    for (var f = 0; f <= 8; f++) {
      if (f !== 6) {
        if (!isFunc[8][f]) setFunc(8, f, false);
        if (!isFunc[f][8]) setFunc(f, 8, false);
      }
    }
    for (var f2 = size - 8; f2 < size; f2++) {
      if (!isFunc[8][f2]) setFunc(8, f2, false);
      if (!isFunc[f2][8]) setFunc(f2, 8, false);
    }
    setFunc(size - 8, 8, true);

    // Place data bits (zigzag) with Mask 0: (r + c) % 2 === 0
    var bitIdx = 0;
    var totalBits = finalCodewords.length * 8;
    var up = true;
    for (var col = size - 1; col >= 1; col -= 2) {
      if (col === 6) col = 5;
      for (var step = 0; step < size; step++) {
        var row = up ? size - 1 - step : step;
        for (var dx = 0; dx < 2; dx++) {
          var cc2 = col - dx;
          if (!isFunc[row][cc2]) {
            var bit = 0;
            if (bitIdx < totalBits) {
              bit = (finalCodewords[bitIdx >>> 3] >>> (7 - (bitIdx & 7))) & 1;
              bitIdx++;
            }
            if ((row + cc2) % 2 === 0) bit ^= 1;
            mat[row][cc2] = bit;
          }
        }
      }
      up = !up;
    }

    // Format info for ECC Level L (01) + Mask 0 (000) => 5-bit data = 01000 -> BCH+mask = 0x77C4 (111011111000100)
    var fmt = 0x77c4;
    for (var k = 0; k < 6; k++) setFunc(8, k, ((fmt >>> (14 - k)) & 1) === 1);
    setFunc(8, 7, ((fmt >>> 8) & 1) === 1);
    setFunc(8, 8, ((fmt >>> 7) & 1) === 1);
    setFunc(7, 8, ((fmt >>> 6) & 1) === 1);
    for (var k2 = 0; k2 < 6; k2++) setFunc(5 - k2, 8, ((fmt >>> (5 - k2)) & 1) === 1);

    for (var k3 = 0; k3 < 8; k3++) setFunc(8, size - 1 - k3, ((fmt >>> k3) & 1) === 1);
    for (var k4 = 0; k4 < 7; k4++) setFunc(size - 7 + k4, 8, ((fmt >>> (14 - k4)) & 1) === 1);

    return { size: size, matrix: mat };
  }

  function renderSvg(text, pxSize) {
    var qr = buildMatrix(text);
    var size = qr.size;
    var mat = qr.matrix;
    var quiet = 2;
    var total = size + quiet * 2;
    var dim = pxSize || 112;
    var paths = [];
    for (var r = 0; r < size; r++) {
      for (var c = 0; c < size; c++) {
        if (mat[r][c]) {
          paths.push("M" + (c + quiet) + "," + (r + quiet) + "h1v1h-1z");
        }
      }
    }
    return (
      '<svg xmlns="http://www.w3.org/2000/svg" width="' + dim + '" height="' + dim + '" viewBox="0 0 ' + total + " " + total + '" shape-rendering="crispEdges" role="img" aria-label="Waybill QR code">' +
      '<rect width="100%" height="100%" fill="#FFFFFF"/>' +
      '<path d="' + paths.join("") + '" fill="#111827"/>' +
      "</svg>"
    );
  }

  global.StowQR = { renderSvg: renderSvg };
})(window);
