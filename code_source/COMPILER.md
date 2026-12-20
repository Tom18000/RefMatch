# Recompiler RefMatch.exe soi-même

RefMatch.exe = **lanceur** (launcher.c, compilé) + **moteur** (zip ajouté à la fin) + **en-queue** de 48 octets
(`LPFECZIP` + taille du zip + SHA-256 du zip). Le lanceur vérifie cette empreinte avant toute utilisation.

## 1. Récupérer les composants (versions et empreintes : COMPOSANTS_ET_EMPREINTES.md)
```
pip download --no-deps --platform win_amd64 --python-version 4.02 --only-binary=:all: \
  pypdf==7.4.1 pypdfium2==5.15.2 pillow==13.0.0 tesserocr==2.13.0 tkinter-embed==3.12.2
curl -LO https://api.nuget.org/v3-flatcontainer/python/3.12.8/python.3.12.8.nupkg
curl -LO https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/main/fra.traineddata
sha256sum *        # comparer avec COMPOSANTS_ET_EMPREINTES.md
```

## 2. Construire le dossier moteur
```
moteur/python/   <- contenu de tools/ du .nupkg
                    + les wheels décompressées dans python/Lib/site-packages
                    + tkinter-embed : _tkinter.pyd, tcl86t.dll, tk86t.dll, zlib1.dll -> python/DLLs,
                      tkinter/ -> python/Lib/tkinter, data/tcl/{tcl8.6,tk8.6,tcl8} -> python/tcl
moteur/app/refmatch.py
moteur/app/tessdata/fra.traineddata
```
Puis **retirer** : python/DLLs/{_socket.pyd,_ssl.pyd,libssl-3.dll,libcrypto-3.dll,_hashlib.pyd,_overlapped.pyd,
_asyncio.pyd,_multiprocessing.pyd,_msi.pyd,_wmi.pyd,winsound.pyd,_sqlite3.pyd,sqlite3.dll},
python/Lib/{test,idlelib,turtledemo,ensurepip,lib2to3}, python/{include,libs,Scripts},
site-packages/tesserocr.libs/{libssh2-*.dll,libcrypto-3-x64-*.dll,psl-5-*.dll},
python/tcl/tk8.6/demos, python/tcl/tcl8/8.6/http-*.tm, python/tcl/tcl8/8.5/tcltest-*.tm.
Et **remplacer** site-packages/tesserocr.libs/libcurl-e0fdbb063f598a8667e1c1cab385f36f.dll par la DLL compilée depuis curl_stub.c.

## 3. Compiler (Linux avec mingw-w64, ou MSYS2 sous Windows)
```
x86_64-w64-mingw32-gcc -shared -O2 -s -o libcurl-stub.dll curl_stub.c
x86_64-w64-mingw32-gcc -municode -mwindows -DUNICODE -D_UNICODE -D_WIN32_WINNT=0x0A00 -O2 -s \
  -o launcher.exe launcher.c -lshell32 -lbcrypt
```

## 4. Assembler
```python
import struct, hashlib, shutil
shutil.make_archive("moteur", "zip", "moteur")      # zip contenant python/ et app/
z = open("moteur.zip", "rb").read(); L = open("launcher.exe", "rb").read()
pad = (-(len(L) + len(z) + 48)) % 8                   # alignement pour la signature Authenticode
open("RefMatch.exe", "wb").write(L + b"\0" * pad + z + b"LPFECZIP" + struct.pack("<Q", len(z)) + hashlib.sha256(z).digest())
```
Un zip recréé n'aura pas exactement la même empreinte que celui livré (dates des fichiers dans le zip) :
la comparaison fiable se fait composant par composant, avec le tableau des empreintes.
