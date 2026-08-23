#import <React/RCTBridgeModule.h>
#import <React/RCTEventEmitter.h>

// A Swift RCTEventEmitter is invisible to the bridge until Objective-C
// registers it, so JS's `NativeModules.VeritasNative` lookup needs this file.
// The emitter's own addListener/removeListeners come from RCTEventEmitter.
@interface RCT_EXTERN_MODULE(VeritasNative, RCTEventEmitter)

RCT_EXTERN_METHOD(start
                  : (NSDictionary *)options resolver
                  : (RCTPromiseResolveBlock)resolve rejecter
                  : (RCTPromiseRejectBlock)reject)

RCT_EXTERN_METHOD(stop
                  : (RCTPromiseResolveBlock)resolve rejecter
                  : (RCTPromiseRejectBlock)reject)

@end
