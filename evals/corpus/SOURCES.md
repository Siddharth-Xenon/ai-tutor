# Eval corpus

The fixed Library every experiment indexes (see `evals/goldens/README.md`). Goldens cite these files by name, with 1-based page numbers within each file.

## Source and licence

- **Book:** *Mathematics: Textbook for Class X*, National Council of Educational Research and Training (NCERT), rationalised edition, "Reprint 2026-27".
- **Licence:** © NCERT, all rights reserved. Not openly licensed. NCERT publishes the chapters as free PDF downloads, and they are used here unmodified for non-commercial evaluation only. This is a deliberate deviation from the spec's "openly licensed" rule.
- **Not in git:** the PDFs are gitignored (`evals/corpus/*.pdf`). To rebuild the corpus, download each URL below, save it under the listed filename, and check its SHA-256. NCERT reissues the book yearly under the same URLs, so a hash mismatch means the file has changed and the goldens' page numbers may no longer hold.
- **Downloaded:** 2026-12-01, one PDF per chapter, from the URLs below. Files are renamed so that the filename, which the app shows as the Source title, names the chapter.

| File | Pages | Source URL | SHA-256 |
|---|---|---|---|
| `ncert-class10-maths-ch01-real-numbers.pdf` | 9 | https://ncert.nic.in/textbook/pdf/jemh101.pdf | `bd6466e8e7d437af89d7e640ff8381e68b57f91bf56cd4ce345ca031091d748f` |
| `ncert-class10-maths-ch02-polynomials.pdf` | 14 | https://ncert.nic.in/textbook/pdf/jemh102.pdf | `f040ca888111fc005d6c1ed4153bbaddaeb3d001272b7a952e2421bb3190250d` |
| `ncert-class10-maths-ch03-pair-of-linear-equations-in-two-variables.pdf` | 14 | https://ncert.nic.in/textbook/pdf/jemh103.pdf | `d04ef69d830a97243be9bd1cab0aa82399056f0f4a621bb71bbe97ecd1dfa147` |
| `ncert-class10-maths-ch04-quadratic-equations.pdf` | 11 | https://ncert.nic.in/textbook/pdf/jemh104.pdf | `9aca4b28ad57ae78a5e69ce67d19344c44b1390c5b8afd13db83b46ad54e8e9d` |
| `ncert-class10-maths-ch05-arithmetic-progressions.pdf` | 24 | https://ncert.nic.in/textbook/pdf/jemh105.pdf | `1367857e5cd3206b1862655d17bf31778e6af768821d8dfc8c71d3ea0e19274c` |
| `ncert-class10-maths-ch06-triangles.pdf` | 26 | https://ncert.nic.in/textbook/pdf/jemh106.pdf | `028a1243ccd005e952fca0f9c498be86cd526b74deb0bc6cd5147e15eef12f58` |
| `ncert-class10-maths-ch07-coordinate-geometry.pdf` | 14 | https://ncert.nic.in/textbook/pdf/jemh107.pdf | `ca7a4c2071221ddad13eca8c3bf2deba6be2f21b2a47b07f10443131bad53f04` |
| `ncert-class10-maths-ch08-introduction-to-trigonometry.pdf` | 20 | https://ncert.nic.in/textbook/pdf/jemh108.pdf | `5a4033fd2ab3fbb245f783a3e2c24fb5c31a00ae7fa7b9a7212633d11e06d2ac` |
| `ncert-class10-maths-ch09-some-applications-of-trigonometry.pdf` | 11 | https://ncert.nic.in/textbook/pdf/jemh109.pdf | `89c6c125039bfb8c7708b6bc5a27321021de629d4a1608f7f94812a96698f63f` |
| `ncert-class10-maths-ch10-circles.pdf` | 10 | https://ncert.nic.in/textbook/pdf/jemh110.pdf | `aef0ee7e58d4ec4dc043e943843da7981b4b782483b7b8b8bcdd08657bad1ae3` |
| `ncert-class10-maths-ch11-areas-related-to-circles.pdf` | 7 | https://ncert.nic.in/textbook/pdf/jemh111.pdf | `1c73d7750139b63e98acf3682a7cae1a9bd163ed40d8e90e2199ab72e99c73b1` |
| `ncert-class10-maths-ch12-surface-areas-and-volumes.pdf` | 10 | https://ncert.nic.in/textbook/pdf/jemh112.pdf | `5108400be07a99d6df322df607b90d51ba841f8a060276d05f9e75accc2b8be9` |
| `ncert-class10-maths-ch13-statistics.pdf` | 31 | https://ncert.nic.in/textbook/pdf/jemh113.pdf | `18815e1f62dfd05048e7539a2444007409b3d20b6dc62a57f69702f236511929` |
| `ncert-class10-maths-ch14-probability.pdf` | 16 | https://ncert.nic.in/textbook/pdf/jemh114.pdf | `d5f516dc7109fe926ae7388aac3f4b87a776e41098fc517baec0eec000528d11` |

## Extraction check (PyMuPDF)

Every PDF opens and every page has a text layer: there are no image-only pages. Checked on 2026-12-01 with both `page.get_text()` and the app's own `PyMuPdfExtractor` (pymupdf4llm): 216 of the 217 pages return text. The exception, `ch04` p11, is NCERT's blank "NOTE" page. Section headings ("4.1 Introduction", "EXERCISE 6.1") come out as markdown `#` lines, which the chunker splits on. Chapter titles with drop caps come out split, e.g. `<mark>A</mark> RITHMETIC`.

Known quirks that goldens must respect:

- **Maths symbols come out as private-use codepoints.** NCERT sets symbols in the Symbol font, so PyMuPDF returns them in U+F020–U+F0FF; for example U+F071 for θ, U+F02D for −, U+F03D for =, and U+F061/F062/F067 for α/β/γ. 14 of the 217 pages are more than 5% such glyphs. Prose (`–` U+2013, `×`) extracts normally.
- **Fractions and stacked expressions are flattened**, one token per line, in an order that doesn't read as maths.
- **Every page carries a running header** ("MATHEMATICS" or the chapter title), a page number and "Reprint 2026-27".

So take golden `quote`s from prose (definitions, theorem statements, explanations in words), never from equations or from lines containing Greek letters.
