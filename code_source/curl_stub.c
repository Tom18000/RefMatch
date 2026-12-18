/* Remplace libcurl dans le moteur OCR : Tesseract est lie a libcurl (lecture
   d'images par URL), fonction jamais utilisee ici. Ce stub garantit qu'aucune
   requete reseau ne peut partir via Tesseract : toutes les fonctions echouent. */
#include <stddef.h>
#define API __declspec(dllexport)
API void *curl_easy_init(void) { return NULL; }
API int curl_easy_setopt(void *h, int opt, ...) { (void)h; (void)opt; return 2; }
API int curl_easy_perform(void *h) { (void)h; return 2; }
API void curl_easy_cleanup(void *h) { (void)h; }
API const char *curl_easy_strerror(int c) { (void)c; return "reseau desactive (LierPiecesFEC)"; }
