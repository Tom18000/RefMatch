// RefMatch - lanceur Windows portable (interface graphique).
// - Verifie l'empreinte SHA-256 du moteur embarque avant de l'utiliser.
// - L'extrait dans un sous-dossier cache du dossier de l'exe, traite ce dossier,
//   puis supprime le sous-dossier. Rien n'est installe (ni registre, ni AppData).
// - Aucun acces reseau. Compatible avec une signature Authenticode (signtool).
#include <windows.h>
#include <bcrypt.h>
#include <shellapi.h>
#include <stdio.h>
#include <wchar.h>

#define TRAILER 48  /* "LPFECZIP" + longueur (8 octets) + SHA-256 (32 octets) */

static int fail(const wchar_t *m){ MessageBoxW(NULL, m, L"RefMatch - erreur", MB_OK | MB_ICONERROR); return 1; }

static int is_reparse(const wchar_t *p){
    DWORD a = GetFileAttributesW(p);
    return a != INVALID_FILE_ATTRIBUTES && (a & FILE_ATTRIBUTE_REPARSE_POINT);
}
static void rmtree(const wchar_t *dir){
    if (GetFileAttributesW(dir) == INVALID_FILE_ATTRIBUTES || is_reparse(dir)) return;
    wchar_t from[MAX_PATH + 2]; memset(from, 0, sizeof from); wcsncpy(from, dir, MAX_PATH);
    SHFILEOPSTRUCTW op = {0}; op.wFunc = FO_DELETE; op.pFrom = from;
    op.fFlags = FOF_NO_UI | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI;
    SHFileOperationW(&op);
}
static int rd_at(HANDLE h, LONGLONG off, void *buf, DWORD n){
    LARGE_INTEGER p; p.QuadPart = off; DWORD r = 0;
    return SetFilePointerEx(h, p, NULL, FILE_BEGIN) && ReadFile(h, buf, n, &r, NULL) && r == n;
}
/* Fin des donnees ajoutees : debut de la table de signature si l'exe est signe. */
static LONGLONG data_end(HANDLE h, LONGLONG size){
    IMAGE_DOS_HEADER dos; DWORD sig; IMAGE_FILE_HEADER fh; WORD magic;
    if (!rd_at(h, 0, &dos, sizeof dos) || dos.e_magic != IMAGE_DOS_SIGNATURE) return size;
    if (!rd_at(h, dos.e_lfanew, &sig, 4) || sig != IMAGE_NT_SIGNATURE) return size;
    if (!rd_at(h, dos.e_lfanew + 4, &fh, sizeof fh)) return size;
    LONGLONG opt = dos.e_lfanew + 4 + sizeof fh;
    if (!rd_at(h, opt, &magic, 2) || magic != IMAGE_NT_OPTIONAL_HDR64_MAGIC) return size;
    IMAGE_DATA_DIRECTORY sec;
    if (!rd_at(h, opt + offsetof(IMAGE_OPTIONAL_HEADER64, DataDirectory) + IMAGE_DIRECTORY_ENTRY_SECURITY * sizeof sec, &sec, sizeof sec)) return size;
    if (sec.VirtualAddress && sec.Size && sec.VirtualAddress <= size) return sec.VirtualAddress;
    return size;
}

int WINAPI wWinMain(HINSTANCE hi, HINSTANCE hp, PWSTR cl, int show){
    (void)hi; (void)hp; (void)cl; (void)show;
    SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32);   /* anti-detournement de DLL */
    int argc = 0; wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    wchar_t exe[MAX_PATH], dir[MAX_PATH], target[MAX_PATH], py[MAX_PATH], zip[MAX_PATH], tmp[MAX_PATH], cmd[8192];
    GetModuleFileNameW(NULL, exe, MAX_PATH);
    wcscpy(dir, exe); wchar_t *s = wcsrchr(dir, L'\\'); if (s) *s = 0;
    swprintf(target, MAX_PATH, L"%ls\\_moteur_temporaire_RefMatch", dir);
    if (is_reparse(target)) return fail(L"le dossier temporaire est un lien : arret par securite");
    rmtree(target);
    if (!CreateDirectoryW(target, NULL)) return fail(L"impossible de creer le dossier temporaire (dossier en lecture seule ?)");
    SetFileAttributesW(target, FILE_ATTRIBUTE_HIDDEN);
    swprintf(tmp, MAX_PATH, L"%ls\\tmp", target); CreateDirectoryW(tmp, NULL);
    swprintf(py, MAX_PATH, L"%ls\\python\\pythonw.exe", target);

    HANDLE h = CreateFileW(exe, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    if (h == INVALID_HANDLE_VALUE) { rmtree(target); return fail(L"lecture de l'exe impossible"); }
    LARGE_INTEGER fsz; GetFileSizeEx(h, &fsz);
    LONGLONG end = data_end(h, fsz.QuadPart), tpos = -1;
    unsigned char tr[TRAILER];
    for (LONGLONG e = end; e >= end - 16 && e >= TRAILER; e--)   /* tolere un alignement */
        if (rd_at(h, e - TRAILER, tr, TRAILER) && !memcmp(tr, "LPFECZIP", 8)) { tpos = e - TRAILER; break; }
    if (tpos < 0) { CloseHandle(h); rmtree(target); return fail(L"exe incomplet ou modifie"); }
    unsigned long long len; memcpy(&len, tr + 8, 8);
    if ((LONGLONG)len > tpos) { CloseHandle(h); rmtree(target); return fail(L"exe incomplet ou modifie"); }

    BCRYPT_ALG_HANDLE alg; BCRYPT_HASH_HANDLE hh; unsigned char digest[32];
    BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, NULL, 0);
    BCryptCreateHash(alg, &hh, NULL, 0, NULL, 0, 0);
    swprintf(zip, MAX_PATH, L"%ls\\moteur.zip", target);
    HANDLE o = CreateFileW(zip, GENERIC_WRITE, 0, NULL, CREATE_NEW, 0, NULL);
    if (o == INVALID_HANDLE_VALUE) { CloseHandle(h); rmtree(target); return fail(L"ecriture impossible dans le dossier"); }
    static unsigned char buf[1 << 20]; unsigned long long left = len;
    LARGE_INTEGER p; p.QuadPart = tpos - (LONGLONG)len; SetFilePointerEx(h, p, NULL, FILE_BEGIN);
    while (left) {
        DWORD n = left > sizeof buf ? sizeof buf : (DWORD)left, r = 0, w;
        if (!ReadFile(h, buf, n, &r, NULL) || !r) break;
        BCryptHashData(hh, buf, r, 0); WriteFile(o, buf, r, &w, NULL); left -= r;
    }
    CloseHandle(o); CloseHandle(h);
    BCryptFinishHash(hh, digest, 32, 0); BCryptDestroyHash(hh); BCryptCloseAlgorithmProvider(alg, 0);
    if (left || memcmp(digest, tr + 16, 32)) { rmtree(target); return fail(L"empreinte du moteur invalide : exe modifie ou corrompu, arret"); }

    wchar_t sys[MAX_PATH]; GetSystemDirectoryW(sys, MAX_PATH);
    swprintf(cmd, 8192, L"\"%ls\\tar.exe\" -xf \"%ls\" -C \"%ls\"", sys, zip, target);
    STARTUPINFOW si = { sizeof si }; PROCESS_INFORMATION pi; DWORD code;
    if (!CreateProcessW(NULL, cmd, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, target, &si, &pi)) { rmtree(target); return fail(L"tar.exe introuvable (Windows 10 1803+ requis)"); }
    WaitForSingleObject(pi.hProcess, INFINITE); GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess); CloseHandle(pi.hThread); DeleteFileW(zip);
    if (code) { rmtree(target); return fail(L"extraction du moteur echouee"); }

    /* fichiers temporaires eventuels : dans le sous-dossier, jamais dans %TEMP% */
    SetEnvironmentVariableW(L"TEMP", tmp); SetEnvironmentVariableW(L"TMP", tmp);
    SetEnvironmentVariableW(L"PYTHONHOME", NULL); SetEnvironmentVariableW(L"PYTHONPATH", NULL);
    wchar_t tcl[MAX_PATH];
    swprintf(tcl, MAX_PATH, L"%ls\\python\\tcl\\tcl8.6", target); SetEnvironmentVariableW(L"TCL_LIBRARY", tcl);
    swprintf(tcl, MAX_PATH, L"%ls\\python\\tcl\\tk8.6", target); SetEnvironmentVariableW(L"TK_LIBRARY", tcl);
    int n = swprintf(cmd, 8192, L"\"%ls\" -I -B -X utf8 \"%ls\\app\\refmatch.py\" --dossier \"%ls\"", py, target, dir);
    for (int i = 1; i < argc; i++) {
        if (wcschr(argv[i], L'"') || !wcsncmp(argv[i], L"--dossier", 9)) continue;  /* dossier impose */
        n += swprintf(cmd + n, 8192 - n, L" \"%ls\"", argv[i]);
    }
    if (!CreateProcessW(NULL, cmd, NULL, NULL, FALSE, 0, NULL, target, &si, &pi)) { rmtree(target); return fail(L"lancement du moteur impossible"); }
    WaitForSingleObject(pi.hProcess, INFINITE); GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess); CloseHandle(pi.hThread);
    rmtree(target);
    if (code == 2) fail(L"RefMatch s'est arrete sur une erreur. Le detail est dans le fichier refmatch_erreur.txt du dossier.");
    return (int)code;
}
