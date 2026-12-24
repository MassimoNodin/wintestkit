using System;
using System.Collections.Generic;
using System.Windows.Automation.Peers;

namespace WinTestKit.Inspector.Agent.Inspection.Members
{
    /// <summary>The item peers of one items control by the item they stand for, collected in one pass instead of one search per item.</summary>
    internal sealed class ItemPeerMap
    {
        private readonly List<ItemAutomationPeer> peers = new List<ItemAutomationPeer>();
        private readonly Dictionary<object, ItemAutomationPeer> byItem = new Dictionary<object, ItemAutomationPeer>();

        internal ItemPeerMap(AutomationPeer owner)
        {
            Collect(owner);
            try
            {
                // The first peer of equal items, as a search from the top finds it.
                foreach (ItemAutomationPeer peer in peers)
                    if (peer.Item is object item && !byItem.ContainsKey(item)) byItem.Add(item, peer);
            }
            catch (Exception) { byItem.Clear(); /* The application's items cannot be hashed; they are compared one by one. */ }
        }

        private void Collect(AutomationPeer owner)
        {
            List<AutomationPeer>? children = owner.GetChildren();
            if (children == null) return;
            foreach (AutomationPeer child in children)
            {
                if (child is ItemAutomationPeer peer) peers.Add(peer);
                // TreeView item peers own nested items rather than the root peer.
                if (child is TreeViewItemAutomationPeer) Collect(child);
            }
        }

        internal ItemAutomationPeer? Find(object? item)
        {
            if (item != null && byItem.TryGetValue(item, out ItemAutomationPeer? found)) return found;
            // Hashed differently than it compares, or not a child of the control: only a search can tell.
            foreach (ItemAutomationPeer peer in peers)
                if (Equals(peer.Item, item)) return peer;
            return null;
        }
    }
}
