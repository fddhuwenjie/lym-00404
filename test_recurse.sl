fun count(n) {
  print n;
  if (n == 0) {
    return 0;
  }
  return count(n - 1) + 1;
}
print count(5);
