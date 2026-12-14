"use client";

import { useQuery } from "@tanstack/react-query";

import { fetchAccount } from "@/lib/workspace";

export function useAccount() {
  return useQuery({
    queryKey: ["account"],
    queryFn: fetchAccount,
    retry: false,
  });
}
