# Configurare LaTeX în VS Code (Windows)

Ghid pas cu pas pentru a compila documentația LaTeX și a vedea previzualizarea PDF direct în VS Code.

## 1. Instalează MiKTeX

Deschide **PowerShell** sau **Command Prompt** și rulează:

```bash
winget install MiKTeX.MiKTeX
```

## 2. Setează MiKTeX să instaleze pachetele automat

1. Deschide **MiKTeX Console** din meniul Start.
2. Dacă te întreabă, alege **„Switch to user mode”** (sau modul în care l-ai instalat).
3. Mergi la tab-ul **Settings** → secțiunea **General**.
4. La **„You can choose whether missing packages are to be installed on-the-fly”** selectează **`Always`**.

## 3. Instalează Strawberry Perl

Extensia folosește `latexmk` pentru compilare, iar `latexmk` are nevoie de **Perl**. MiKTeX nu îl include.

```bash
winget install StrawberryPerl.StrawberryPerl
```

## 4. Repornește și verifică instalarea

1. **Închide complet VS Code** (toate ferestrele) și orice terminal deschis, ca să fie preluat noul `PATH`.
   - Dacă tot nu merge, deconectează-te din Windows (Sign out) și reconectează-te.
2. Deschide un terminal nou și rulează:

```bash
pdflatex --version
```

```bash
latexmk --version
```

## 5. Instalează extensia LaTeX Workshop

1. Deschide **VS Code**.
2. Apasă `Ctrl+Shift+X` (panoul **Extensions**).
3. Caută **`LaTeX Workshop`** (autor: **James Yu**, ID: `James-Yu.latex-workshop`).
4. Apasă **Install**.

## 6. Pune fișierele generate în folderul `build/`

La fiecare compilare, LaTeX creează multe fișiere auxiliare (`.aux`, `.log`, `.toc`, `.lof`, `.fls`, `.fdb_latexmk`, `.synctex.gz` etc.). Le trimitem pe toate în `build/`.

1. Apasă `Ctrl+,` (Settings).
2. Caută **`latex-workshop.latex.outDir`**.
3. Setează valoarea la:

```
%DIR%/build
```

## 7. Compilează și vezi PDF-ul

1. Deschide fișierul `.tex` (de exemplu `documentation/Raport.tex`).
2. Verifică în colțul din dreapta-jos al VS Code că limbajul este **LaTeX** (nu „Plain Text”).
3. **Salvează** fișierul (`Ctrl+S`) – compilarea pornește automat. Sau apasă `Ctrl+Alt+B`.
4. Apasă `Ctrl+Alt+V` și alege **„View in VSCode tab”** pentru previzualizare.

Prima compilare poate dura mai mult, pentru că MiKTeX descarcă pachetele necesare.