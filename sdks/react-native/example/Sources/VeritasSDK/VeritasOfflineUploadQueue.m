#import "VeritasOfflineUploadQueue.h"
#import "VeritasSDK-Swift.h"

BOOL VeritasRegisterOfflineUploadBackgroundTask(void) {
  return [OfflineUploadQueue registerBackgroundTask];
}
