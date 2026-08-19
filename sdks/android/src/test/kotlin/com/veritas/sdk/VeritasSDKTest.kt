package com.veritas.sdk

import kotlin.test.Test
import kotlin.test.assertEquals

class VeritasSDKTest {
    @Test
    fun initHoldsToken() {
        val sdk = VeritasSDK("tok_test")
        assertEquals("tok_test", sdk.token)
    }
}
