# DeepYomi の同梱ライブラリ

DeepYomi 本体のライセンスは同じフォルダの `LICENSE` に記載しています。以下の JavaScript ライブラリと、Python 同梱版に含まれる各ソフトウェアには、それぞれの利用条件が適用されます。

## Python 同梱版

- macOS・Linux の先行配布候補には `licenses/CPython.txt` も収録します。対象の Python の版に合わせた第三者ソフトウェアと Expat の表記です。Mac のアプリ版では PyObjC の Cocoa フレームワークの文書に加え、[PyObjC Core 13.1 のソース配布物](https://pypi.org/project/pyobjc-core/13.1/#files) の License.txt を `licenses/pyobjc-core-13.1.txt` に収録します。
- Linux の `licenses/linux/system.tsv` は OS から読み込むようにしたライブラリと、ビルド環境でのパッケージ情報です。記載の版をインストールする必要はありません。Python が利用するシステムの OpenSSL は OS の更新によって変わります。
- Mac・Linux の検証版には `licenses/POSIX-Rust.txt` を収録します。cryptography 51.0.1・rpds-py 2026.9.1 の Rust 依存物、OpenSSL の表記です。Python と cryptography が読み込んだ OpenSSL の版は末尾に記録されます。ソースからビルドした場合は配布済みの wheel と異なる版を使うことがあります。[OpenSSL のライセンス](https://openssl-library.org/source/license/)を参照してください。共通の表記は `notices/Windows-Rust.txt` の見出しを除いた部分、補足は `notices/POSIX-Rust.txt` にあります。複数環境の依存物とビルド用の部品も含みます。
- `licenses/Python.txt` に Python の配布元の表記、`licenses/<パッケージ名>/` にビルド環境から取得したライセンス、著作権表示などを収録します。
- `licenses/build-packages.txt` はビルド環境の Python とパッケージのバージョン一覧です。ビルド専用のツールも含み、OS 由来の共有ライブラリは列挙していません。
- Linux 検証版の `licenses/linux/libraries.tsv` は `_internal/` 直下の共有ライブラリ実体の SHA-256 と出典です。Debian 系でシステムのファイルと内容が一致し、提供パッケージを特定できたものは、パッケージ名・版・ソース名・ソース版を記録し、取得できた著作権表示を同じフォルダ以下に収録します。共有のライセンス文書は `common-licenses/` を参照してください。`REVIEW` は確認が必要な項目です。Python パッケージ内部のライブラリや静的リンクされた依存物はこの一覧の対象外です。
- Windows 先行版には `licenses/CPython-3.12.5.txt` と `licenses/Windows-Rust.txt` も収録します。前者は [Python 3.12.5 の文書](https://github.com/python/cpython/blob/v3.12.5/Doc/license.rst) の第三者ソフトウェアの表記と [Expat の追加表記](https://github.com/python/cpython/blob/v3.12.5/Modules/expat/COPYING) です。後者は cryptography と rpds-py に関連する Rust 依存物や OpenSSL の表記です。ソース版では `notices/` を参照してください。
- HTTPS の検証に使う certifi の証明書バンドルは [Mozilla Public License 2.0](https://www.mozilla.org/en-US/MPL/2.0/) の対象です。ソースは [certifi のリリース履歴](https://pypi.org/project/certifi/#history) から、上記一覧の certifi と同じバージョンを選び、Download files の Source Distribution で取得できます。
- [PyInstaller のライセンスと例外規定](https://pyinstaller.org/en/stable/license.html) および `licenses/pyinstaller/COPYING.txt` も参照してください。
- Windows 版の Python に付属する Microsoft のコードには `licenses/Python.txt` の「Additional Conditions for this Windows binary build」が適用されます。再配布時には [Microsoft の再頒布条件](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files?view=msvc-170) を確認してください。Windows 10・11 では OS の [Universal CRT](https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment?view=msvc-170) を利用します。

## KaTeX 0.18.10

ソース版の `app/static/katex.js` は端末の VS Code の mermaid-markdown-features に含まれる KaTeX の ES モジュールです。未使用のバンドラ補助モジュールの import を除いて同梱しています。ライセンス表記は VS Code の ThirdPartyNotices.txt の KaTeX 項目に基づきます。

```text
https://katex.org/

Copyright (c) 2014-2018 Khan
Copyright (c) 2013 MathJax Project
Copyright (c) 2014-2018 Khan Academy
Copyright (c) 2015-2018 Martin Hensel
Copyright (c) 2013 The MathJax Consortium
Copyright (c) 2009-2010 Design Science, Inc.
Copyright (c) 2011-2015 The MathJax Consortium
Copyright 1995, 2009 American Mathematical Society
(c) 2009-2010, Design Science, Inc. <www.mathjax.org>
Copyright (c) 2014-2018 Khan Academy www.khanacademy.org
Copyright (c) 2014-2017 Khan Academy <www.khanacademy.org>
Copyright (c) 2014-2018 Khan Academy <www.khanacademy.org>
Copyright (c) 2013-2020 Khan Academy and other contributors
Copyright (c) 2009-2010, Design Science, Inc. www.mathjax.org
Copyright (c) 2009-2010, Design Science, Inc. <www.mathjax.org>

The MIT License (MIT)

Copyright (c) 2013-2020 Khan Academy and other contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Marked 17.0.5

ソース版の `app/static/marked.js` は端末の marked パッケージの ESM ビルドです。ソースマップ参照を除いて同梱しています。

```text
# License information

## Contribution License Agreement

If you contribute code to this project, you are implicitly allowing your code
to be distributed under the MIT license. You are also implicitly verifying that
all code is your original work. `</legalese>`

## Marked

Copyright (c) 2018+, MarkedJS (https://github.com/markedjs/)
Copyright (c) 2011-2018, Christopher Jeffrey (https://github.com/chjj/)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.

## Markdown

Copyright © 2004, John Gruber
http://daringfireball.net/
All rights reserved.

Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following conditions are met:

* Redistributions of source code must retain the above copyright notice, this list of conditions and the following disclaimer.
* Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following disclaimer in the documentation and/or other materials provided with the distribution.
* Neither the name “Markdown” nor the names of its contributors may be used to endorse or promote products derived from this software without specific prior written permission.

This software is provided by the copyright holders and contributors “as is” and any express or implied warranties, including, but not limited to, the implied warranties of merchantability and fitness for a particular purpose are disclaimed. In no event shall the copyright owner or contributors be liable for any direct, indirect, incidental, special, exemplary, or consequential damages (including, but not limited to, procurement of substitute goods or services; loss of use, data, or profits; or business interruption) however caused and on any theory of liability, whether in contract, strict liability, or tort (including negligence or otherwise) arising in any way out of the use of this software, even if advised of the possibility of such damage.
```
