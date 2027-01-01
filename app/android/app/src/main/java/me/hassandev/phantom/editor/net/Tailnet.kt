package me.hassandev.phantom.editor.net

import android.content.Context
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/** Whether Tailscale is connected on this phone: a VPN with an address of Tailscale's. */
class Tailnet(context: Context) {
    private val cm = context.getSystemService(ConnectivityManager::class.java)
    private val nets = ConcurrentHashMap.newKeySet<Network>()
    private val state = MutableStateFlow(now())
    val on: StateFlow<Boolean> = state

    /** Goes up with every change of network, so the PC is looked for again right away. */
    val moved = MutableStateFlow(0)

    /** Mobile data, or Wi-Fi that counts: small copies of the videos are played then. */
    val costs get() = cm.isActiveNetworkMetered

    init {
        cm.registerNetworkCallback(
            NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_VPN).removeCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN).build(),
            object : ConnectivityManager.NetworkCallback() {
                override fun onLinkPropertiesChanged(n: Network, p: LinkProperties) { if (p.tailscale()) nets += n else nets -= n; tell() }
                override fun onLost(n: Network) { nets -= n; tell() }
            },
        )
        cm.registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(n: Network) { moved.value++ }
        })
    }

    private fun tell() { state.value = nets.isNotEmpty(); moved.value++ }

    @Suppress("DEPRECATION") // the callback only hears what changes from now on
    private fun now() = cm.allNetworks.any { n ->
        cm.getNetworkCapabilities(n)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true && cm.getLinkProperties(n)?.tailscale() == true && nets.add(n)
    }

    private fun LinkProperties.tailscale() = linkAddresses.any { a -> a.address.hostAddress?.let(::isTailscale) == true }
}
